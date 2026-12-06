"""Authoritative backend Dynamic Policy Engine (`check_policy`) per masterPrompt.md Section B.6.

Evaluates live Odoo ERP ledger state (including Odoo seed credit policies) composed with
active Firestore/DB-stored PolicyRule entries. The AI agent can request validation, but
never overrides this engine.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from app.erp.schemas import ERPLedgerSnapshot
from app.models.entities import PolicyRule, Transaction, User
from app.models.enums import (
    AccountStatus,
    ApprovalRequirement,
    PolicyType,
    TransactionType,
    UserRole,
)
from app.security.rbac import Permission, has_permission


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PolicyViolation(BaseModel):
    policy_id: str
    policy_name: str
    policy_type: PolicyType
    configured_limit: Decimal | None = None
    observed_value: Decimal | None = None
    requirement: ApprovalRequirement
    reason: str


class PolicyValidationResult(BaseModel):
    validation_id: str = Field(default_factory=lambda: f"val_{uuid4().hex[:16]}")
    transaction_id: str
    transaction_version: int
    retailer_id: str
    decision: Literal["ALLOWED", "REQUIRES_APPROVAL", "BLOCKED"]
    violated_policies: list[PolicyViolation] = Field(default_factory=list)
    current_outstanding_balance: Decimal
    projected_outstanding_balance: Decimal
    credit_limit: Decimal
    remaining_credit: Decimal
    applicable_limits: dict[str, str] = Field(default_factory=dict)
    explanation: str
    validated_at: datetime = Field(default_factory=_utc_now)


class PolicyEngine:
    """Stateless authoritative evaluator combining live ERP ledger + configured PolicyRules."""

    @staticmethod
    def _rule_applies(rule: PolicyRule, *, role: UserRole, retailer_id: str) -> bool:
        if not rule.active_status:
            return False
        if rule.applicable_role is not None and rule.applicable_role != role:
            return False
        scope = rule.retailer_scope.strip()
        if scope.upper() != "ALL" and scope != retailer_id:
            return False
        return True

    def check_policy(
        self,
        *,
        transaction: Transaction,
        ledger: ERPLedgerSnapshot,
        actor: User,
        active_rules: list[PolicyRule],
    ) -> PolicyValidationResult:
        """Evaluate a proposed transaction against live ERP ledger and active DB policy rules."""
        violations: list[PolicyViolation] = []
        applicable_limits: dict[str, str] = {
            "odoo_credit_limit": str(ledger.credit_limit),
            "odoo_use_partner_credit_limit": str(ledger.seed_policy.use_partner_credit_limit),
            "odoo_account_status": ledger.account_status.value,
        }

        current_outstanding = ledger.outstanding_balance
        advance_credit = getattr(ledger, "advance_credit", Decimal("0.00"))
        uninvoiced_orders = getattr(ledger, "uninvoiced_orders_total", Decimal("0.00"))
        effective_outstanding = current_outstanding - advance_credit + uninvoiced_orders
        projected_outstanding = max(
            Decimal("0.00"),
            effective_outstanding + transaction.order_total - transaction.cash_received - transaction.return_amount,
        )
        remaining_credit = (
            max(Decimal("0.00"), ledger.credit_limit - projected_outstanding)
            if ledger.credit_limit > Decimal("0")
            else Decimal("0.00")
        )

        # 1. Actor permission check
        if not has_permission(actor, Permission.TRANSACTION_VALIDATE_OWN):
            violations.append(
                PolicyViolation(
                    policy_id="SYS_RBAC_ROLE",
                    policy_name="Representative Transaction Permission",
                    policy_type=PolicyType.TRANSACTION_TYPE_RESTRICTION,
                    requirement=ApprovalRequirement.BLOCK,
                    reason=f"Role '{actor.role.value}' is not permitted to submit field transactions.",
                )
            )

        # 2. Hard block zero-balance collections or overpayments beyond outstanding balance
        if transaction.total_accounted_value > Decimal("0.00"):
            if current_outstanding <= Decimal("0.00"):
                violations.append(
                    PolicyViolation(
                        policy_id="ODOO_ZERO_BALANCE_COLLECTION",
                        policy_name="Zero Outstanding Balance Collection Guard",
                        policy_type=PolicyType.CREDIT_LIMIT,
                        configured_limit=Decimal("0.00"),
                        observed_value=transaction.total_accounted_value,
                        requirement=ApprovalRequirement.BLOCK,
                        reason=(
                            f"Retailer '{ledger.retailer.name}' has ₹{current_outstanding} outstanding "
                            f"balance; cannot collect ₹{transaction.total_accounted_value} without an open due balance."
                        ),
                    )
                )
            elif transaction.total_accounted_value > current_outstanding:
                violations.append(
                    PolicyViolation(
                        policy_id="ODOO_OVERPAYMENT_EXCEEDS_BALANCE",
                        policy_name="Collection Exceeds Outstanding Balance Guard",
                        policy_type=PolicyType.CREDIT_LIMIT,
                        configured_limit=current_outstanding,
                        observed_value=transaction.total_accounted_value,
                        requirement=ApprovalRequirement.BLOCK,
                        reason=(
                            f"Collection/return total ₹{transaction.total_accounted_value} exceeds retailer "
                            f"'{ledger.retailer.name}' current outstanding balance ₹{current_outstanding}."
                        ),
                    )
                )

        # 3. Live Odoo retailer account status & seed credit-limit policy
        if ledger.account_status == AccountStatus.INACTIVE:
            violations.append(
                PolicyViolation(
                    policy_id="ODOO_RETAILER_INACTIVE",
                    policy_name="Odoo Retailer Active Status",
                    policy_type=PolicyType.RETAILER_STATUS,
                    requirement=ApprovalRequirement.BLOCK,
                    reason=f"Retailer '{ledger.retailer.name}' is inactive in Odoo ERP.",
                )
            )
        elif ledger.account_status == AccountStatus.RESTRICTED:
            violations.append(
                PolicyViolation(
                    policy_id="ODOO_RETAILER_RESTRICTED",
                    policy_name="Odoo Restricted Debtor Policy",
                    policy_type=PolicyType.RETAILER_STATUS,
                    requirement=ApprovalRequirement.MANAGER_APPROVAL,
                    reason=(
                        f"Retailer '{ledger.retailer.name}' is marked restricted "
                        f"(trust={ledger.seed_policy.trust_level}) in Odoo ERP; manager approval required."
                    ),
                )
            )
        elif (
            ledger.seed_policy.use_partner_credit_limit
            and ledger.credit_limit > Decimal("0")
            and (ledger.account_status == AccountStatus.CREDIT_HOLD or transaction.order_total > Decimal("0"))
            and projected_outstanding > ledger.credit_limit
        ):
            violations.append(
                PolicyViolation(
                    policy_id="ODOO_CREDIT_LIMIT",
                    policy_name="Odoo Retailer Credit Limit Policy",
                    policy_type=PolicyType.CREDIT_LIMIT,
                    configured_limit=ledger.credit_limit,
                    observed_value=projected_outstanding,
                    requirement=ApprovalRequirement.MANAGER_APPROVAL,
                    reason=(
                        f"Retailer '{ledger.retailer.name}' projected balance ₹{projected_outstanding} "
                        f"exceeds Odoo credit limit ₹{ledger.credit_limit}; Sales Manager approval required."
                    ),
                )
            )

        # 2b. Live Odoo inventory stock check for Sales Order line items
        for item in transaction.order_items:
            if item.available_qty is not None and item.quantity > item.available_qty:
                violations.append(
                    PolicyViolation(
                        policy_id="ODOO_STOCK_SHORTAGE",
                        policy_name="Odoo Inventory Stock Availability",
                        policy_type=PolicyType.APPROVAL_THRESHOLD,
                        configured_limit=item.available_qty,
                        observed_value=item.quantity,
                        requirement=ApprovalRequirement.MANAGER_APPROVAL,
                        reason=(
                            f"Ordered {item.quantity} {item.uom} of '{item.product_name}' "
                            f"exceeds live Odoo stock ({item.available_qty} {item.uom}); "
                            "Sales Manager approval required for backorder."
                        ),
                    )
                )

        # 3. Evaluate active Firestore/DB PolicyRules
        for rule in active_rules:
            if not self._rule_applies(rule, role=actor.role, retailer_id=ledger.retailer.id):
                continue

            applicable_limits[f"{rule.policy_type.value}:{rule.policy_name}"] = str(rule.configured_limit)

            if rule.policy_type == PolicyType.RETURN_CAP:
                if transaction.return_amount > rule.configured_limit:
                    violations.append(
                        PolicyViolation(
                            policy_id=rule.id,
                            policy_name=rule.policy_name,
                            policy_type=rule.policy_type,
                            configured_limit=rule.configured_limit,
                            observed_value=transaction.return_amount,
                            requirement=rule.approval_requirement,
                            reason=(
                                f"Return amount ₹{transaction.return_amount} exceeds configured "
                                f"return cap ₹{rule.configured_limit} ({rule.policy_name})."
                            ),
                        )
                    )

            elif rule.policy_type == PolicyType.CREDIT_LIMIT:
                if projected_outstanding > rule.configured_limit:
                    violations.append(
                        PolicyViolation(
                            policy_id=rule.id,
                            policy_name=rule.policy_name,
                            policy_type=rule.policy_type,
                            configured_limit=rule.configured_limit,
                            observed_value=projected_outstanding,
                            requirement=rule.approval_requirement,
                            reason=(
                                f"Projected balance ₹{projected_outstanding} exceeds policy "
                                f"credit limit ₹{rule.configured_limit} ({rule.policy_name})."
                            ),
                        )
                    )

            elif rule.policy_type == PolicyType.APPROVAL_THRESHOLD:
                if transaction.total_accounted_value > rule.configured_limit:
                    violations.append(
                        PolicyViolation(
                            policy_id=rule.id,
                            policy_name=rule.policy_name,
                            policy_type=rule.policy_type,
                            configured_limit=rule.configured_limit,
                            observed_value=transaction.total_accounted_value,
                            requirement=rule.approval_requirement,
                            reason=(
                                f"Total transaction value ₹{transaction.total_accounted_value} exceeds "
                                f"approval threshold ₹{rule.configured_limit} ({rule.policy_name})."
                            ),
                        )
                    )

            elif rule.policy_type == PolicyType.TRANSACTION_TYPE_RESTRICTION:
                # For delivery reps or role restrictions: checks cash limit / restricted pure cash collection
                if (
                    transaction.transaction_type == TransactionType.CASH_PAYMENT
                    and transaction.cash_received > rule.configured_limit
                ):
                    violations.append(
                        PolicyViolation(
                            policy_id=rule.id,
                            policy_name=rule.policy_name,
                            policy_type=rule.policy_type,
                            configured_limit=rule.configured_limit,
                            observed_value=transaction.cash_received,
                            requirement=rule.approval_requirement,
                            reason=(
                                f"Cash payment ₹{transaction.cash_received} exceeds role restriction "
                                f"limit ₹{rule.configured_limit} ({rule.policy_name})."
                            ),
                        )
                    )

            elif rule.policy_type == PolicyType.RETAILER_STATUS:
                if ledger.account_status != AccountStatus.ACTIVE:
                    violations.append(
                        PolicyViolation(
                            policy_id=rule.id,
                            policy_name=rule.policy_name,
                            policy_type=rule.policy_type,
                            requirement=rule.approval_requirement,
                            reason=(
                                f"Retailer account status is {ledger.account_status.value}; "
                                f"blocked/held under policy '{rule.policy_name}'."
                            ),
                        )
                    )

        # Determine authoritative overall decision
        if any(v.requirement == ApprovalRequirement.BLOCK for v in violations):
            decision: Literal["ALLOWED", "REQUIRES_APPROVAL", "BLOCKED"] = "BLOCKED"
            explanation = "; ".join(v.reason for v in violations)
        elif any(v.requirement == ApprovalRequirement.MANAGER_APPROVAL for v in violations):
            decision = "REQUIRES_APPROVAL"
            explanation = "; ".join(v.reason for v in violations)
        else:
            decision = "ALLOWED"
            explanation = (
                f"Transaction passes all live Odoo credit checks and distributor policies. "
                f"Projected balance: ₹{projected_outstanding} (limit: ₹{ledger.credit_limit})."
            )

        return PolicyValidationResult(
            transaction_id=transaction.id,
            transaction_version=transaction.transaction_version,
            retailer_id=ledger.retailer.id,
            decision=decision,
            violated_policies=violations,
            current_outstanding_balance=current_outstanding,
            projected_outstanding_balance=projected_outstanding,
            credit_limit=ledger.credit_limit,
            remaining_credit=remaining_credit,
            applicable_limits=applicable_limits,
            explanation=explanation,
        )
