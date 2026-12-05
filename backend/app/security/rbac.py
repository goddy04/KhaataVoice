"""Explicit server-side RBAC policy matrix and resource-scoping guards (Section H).

All permissions are authoritative server-side; prompts or frontend state never grant access.
"""

from enum import StrEnum

from app.core.exceptions import AuthorizationError
from app.models.entities import User
from app.models.enums import UserRole


class Permission(StrEnum):
    # Retailers & Live ERP Ledger
    RETAILER_READ_ASSIGNED = "retailer:read:assigned"
    RETAILER_READ_DISTRIBUTOR = "retailer:read:distributor"
    LEDGER_READ_ASSIGNED = "ledger:read:assigned"
    LEDGER_READ_DISTRIBUTOR = "ledger:read:distributor"

    # Transactions
    TRANSACTION_CREATE_DRAFT = "transaction:create:draft"
    TRANSACTION_UPDATE_OWN = "transaction:update:own"
    TRANSACTION_VALIDATE_OWN = "transaction:validate:own"
    TRANSACTION_CONFIRM_OWN = "transaction:confirm:own"
    TRANSACTION_COMMIT_OWN = "transaction:commit:own"
    TRANSACTION_READ_OWN = "transaction:read:own"
    TRANSACTION_READ_DISTRIBUTOR = "transaction:read:distributor"

    # Voice / Agent Sessions
    AGENT_SESSION_USE = "agent:session:use"

    # HITL Approvals
    APPROVAL_READ_OWN = "approval:read:own"
    APPROVAL_READ_ASSIGNED = "approval:read:assigned"
    APPROVAL_READ_DISTRIBUTOR = "approval:read:distributor"
    APPROVAL_DECIDE = "approval:decide"

    # Administration
    ADMIN_USERS_MANAGE = "admin:users:manage"
    ADMIN_POLICIES_MANAGE = "admin:policies:manage"
    ADMIN_SETTINGS_MANAGE = "admin:settings:manage"
    SYSTEM_HEALTH_READ = "system:health:read"

    # Audit & Unit Economics Analytics
    AUDIT_READ = "audit:read"
    ANALYTICS_READ_SUMMARY = "analytics:read:summary"
    ANALYTICS_READ_FULL = "analytics:read:full"


ROLE_PERMISSIONS: dict[UserRole, frozenset[Permission]] = {
    UserRole.FIELD_REPRESENTATIVE: frozenset(
        {
            Permission.RETAILER_READ_ASSIGNED,
            Permission.LEDGER_READ_ASSIGNED,
            Permission.TRANSACTION_CREATE_DRAFT,
            Permission.TRANSACTION_UPDATE_OWN,
            Permission.TRANSACTION_VALIDATE_OWN,
            Permission.TRANSACTION_CONFIRM_OWN,
            Permission.TRANSACTION_COMMIT_OWN,
            Permission.TRANSACTION_READ_OWN,
            Permission.APPROVAL_READ_OWN,
            Permission.AGENT_SESSION_USE,
        }
    ),
    UserRole.DELIVERY_REPRESENTATIVE: frozenset(
        {
            Permission.RETAILER_READ_ASSIGNED,
            Permission.LEDGER_READ_ASSIGNED,
            Permission.TRANSACTION_CREATE_DRAFT,
            Permission.TRANSACTION_UPDATE_OWN,
            Permission.TRANSACTION_VALIDATE_OWN,
            Permission.TRANSACTION_CONFIRM_OWN,
            Permission.TRANSACTION_COMMIT_OWN,
            Permission.TRANSACTION_READ_OWN,
            Permission.APPROVAL_READ_OWN,
            Permission.AGENT_SESSION_USE,
        }
    ),
    UserRole.SALES_MANAGER: frozenset(
        {
            Permission.RETAILER_READ_DISTRIBUTOR,
            Permission.LEDGER_READ_DISTRIBUTOR,
            Permission.TRANSACTION_READ_DISTRIBUTOR,
            Permission.APPROVAL_READ_ASSIGNED,
            Permission.APPROVAL_DECIDE,
            Permission.ANALYTICS_READ_SUMMARY,
        }
    ),
    UserRole.DISTRIBUTOR_ADMIN: frozenset(
        {
            Permission.ADMIN_USERS_MANAGE,
            Permission.ADMIN_POLICIES_MANAGE,
            Permission.ADMIN_SETTINGS_MANAGE,
            Permission.SYSTEM_HEALTH_READ,
            Permission.RETAILER_READ_DISTRIBUTOR,
            Permission.LEDGER_READ_DISTRIBUTOR,
            Permission.TRANSACTION_READ_DISTRIBUTOR,
            Permission.APPROVAL_READ_DISTRIBUTOR,
            Permission.AUDIT_READ,
            Permission.ANALYTICS_READ_SUMMARY,
            Permission.ANALYTICS_READ_FULL,
        }
    ),
    UserRole.AUDITOR: frozenset(
        {
            Permission.AUDIT_READ,
            Permission.TRANSACTION_READ_DISTRIBUTOR,
            Permission.APPROVAL_READ_DISTRIBUTOR,
            Permission.ANALYTICS_READ_SUMMARY,
        }
    ),
}


def get_permissions_for_role(role: UserRole) -> list[str]:
    """Return sorted explicit permission strings granted to a role."""
    return sorted(p.value for p in ROLE_PERMISSIONS.get(role, frozenset()))


def has_permission(user: User, permission: Permission) -> bool:
    """Check if a user's role grants the specified permission."""
    return permission in ROLE_PERMISSIONS.get(user.role, frozenset())


def assert_distributor_scope(user: User, distributor_id: str) -> None:
    """Ensure the acting user belongs to the target distributor."""
    if user.assigned_distributor != distributor_id:
        raise AuthorizationError("Access denied outside assigned distributor scope")


def assert_retailer_access(
    user: User,
    retailer_id: str,
    *,
    retailer_distributor_id: str | None = None,
) -> None:
    """Enforce retailer access scope per role.

    - FIELD_REPRESENTATIVE & DELIVERY_REPRESENTATIVE: must have retailer_id explicitly assigned.
    - SALES_MANAGER, DISTRIBUTOR_ADMIN, AUDITOR: allowed across their assigned distributor.
    """
    if retailer_distributor_id is not None:
        assert_distributor_scope(user, retailer_distributor_id)

    if user.role in (UserRole.FIELD_REPRESENTATIVE, UserRole.DELIVERY_REPRESENTATIVE):
        if retailer_id not in user.assigned_retailer_ids:
            raise AuthorizationError(
                f"Representative is not assigned to retailer '{retailer_id}'"
            )
        return

    if user.role in (UserRole.SALES_MANAGER, UserRole.DISTRIBUTOR_ADMIN, UserRole.AUDITOR):
        return

    raise AuthorizationError("Role is not authorized to access retailer records")
