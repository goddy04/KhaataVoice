"""BigQuery Per-Transaction Unit Economics Engine & Usage Metering Service (F10 — Priority 3).

Responsibilities:
- Manage per-distributor CostAssumptions in Cloud Firestore (or SQLite in offline tests).
- Meter real Vertex AI Gemini Live usage (audio seconds, input/output tokens, retries)
  separately from transparently estimated infrastructure and human HITL handling costs.
- Persist append-only `TransactionUsageCost` records into BigQuery
  (`khaatavoice_audit.transaction_usage_costs`).
- Compute Overview, Per-Transaction Cost Ledger, Agent Usage, and Unit Economics
  (including manual vs. automated savings and multi-volume monthly projections).

Integrity guarantee:
- Measured Vertex AI usage is strictly separated from estimated costs.
- When zero metered rows exist, projections are explicitly labeled `MODEL_ASSUMPTIONS_ONLY`.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.core.config import Settings
from app.models.entities import (
    AgentSession,
    CostAssumptions,
    HITLException,
    Transaction,
    TransactionUsageCost,
    User,
    utc_now,
)
from app.models.enums import (
    ActorType,
    MeasurementType,
    TransactionStatus,
)
from app.persistence.interfaces import PersistenceBundle
from app.services.audit_service import AuditService
from app.services.gcp_pricing_catalog import LiveGCPPricingCatalog

logger = logging.getLogger(__name__)

USD_MICRO = Decimal("0.000001")
TWO_DP = Decimal("0.01")
MILLION = Decimal("1000000")
SIXTY = Decimal("60")


def _q6(value: Decimal) -> Decimal:
    return value.quantize(USD_MICRO, rounding=ROUND_HALF_UP)


def _q2(value: Decimal) -> Decimal:
    return value.quantize(TWO_DP, rounding=ROUND_HALF_UP)


class UnitEconomicsService:
    """Calculates, persists, and aggregates concrete per-transaction unit economics."""

    def __init__(
        self,
        *,
        persistence: PersistenceBundle,
        settings: Settings,
        audit_service: AuditService | None = None,
    ) -> None:
        self._persistence = persistence
        self._settings = settings
        self._audit = audit_service or AuditService(persistence.analytics)

    # ------------------------------------------------------- Cost Assumptions
    def get_assumptions(self, distributor_id: str) -> CostAssumptions:
        existing = self._persistence.operational.get_cost_assumptions(distributor_id)
        base = existing if existing is not None else CostAssumptions(distributor_id=distributor_id)
        if self._persistence.mode == "GCP_LIVE":
            live_catalog = LiveGCPPricingCatalog.get_live_pricing(
                persistence_mode=self._persistence.mode,
                bigquery_region=self._settings.bigquery_location,
            )
            if live_catalog.source == "LIVE_GCP_BILLING_CATALOG":
                sku_ids = ", ".join(
                    meta["sku_id"]
                    for k, meta in live_catalog.skus.items()
                    if k.startswith("vertex_") and meta.get("sku_id")
                )
                return base.model_copy(
                    update={
                        "ai_pricing_source": f"Google Cloud Billing Catalog API LIVE (SKUs: {sku_ids})",
                        "ai_text_input_rate_per_1m_usd": live_catalog.vertex_text_input_per_1m_usd,
                        "ai_audio_input_rate_per_1m_usd": live_catalog.vertex_audio_input_per_1m_usd,
                        "ai_text_output_rate_per_1m_usd": live_catalog.vertex_text_output_per_1m_usd,
                        "ai_audio_output_rate_per_1m_usd": live_catalog.vertex_audio_output_per_1m_usd,
                    }
                )
        return base

    def update_assumptions(
        self,
        *,
        distributor_id: str,
        updates: dict[str, Any],
        admin: User,
    ) -> CostAssumptions:
        current = self.get_assumptions(distributor_id)
        data = current.model_dump()
        changed_fields: list[str] = []
        for key, value in updates.items():
            if value is not None and key in data and key not in ("distributor_id", "updated_at", "updated_by"):
                if data[key] != value:
                    data[key] = value
                    changed_fields.append(key)

        data["distributor_id"] = distributor_id
        data["updated_by"] = admin.id
        data["updated_at"] = utc_now()
        updated = CostAssumptions.model_validate(data)
        saved = self._persistence.operational.upsert_cost_assumptions(updated)

        self._audit.record(
            actor_type=ActorType.ADMIN,
            actor_id=admin.id,
            event_type="ADMIN_COST_ASSUMPTIONS_UPDATED",
            result_status="SUCCESS",
            request_metadata={"distributor_id": distributor_id, "changed_fields": changed_fields},
            response_metadata={
                "manual_processing_minutes_per_txn": str(saved.manual_processing_minutes_per_txn),
                "manual_staff_hourly_wage_usd": str(saved.manual_staff_hourly_wage_usd),
                "monthly_fixed_operating_cost_usd": str(saved.monthly_fixed_operating_cost_usd),
            },
        )
        return saved

    def reset_assumptions(self, *, distributor_id: str, admin: User) -> CostAssumptions:
        defaults = CostAssumptions(
            distributor_id=distributor_id,
            updated_by=admin.id,
            updated_at=utc_now(),
        )
        saved = self._persistence.operational.upsert_cost_assumptions(defaults)
        self._audit.record(
            actor_type=ActorType.ADMIN,
            actor_id=admin.id,
            event_type="ADMIN_COST_ASSUMPTIONS_RESET",
            result_status="SUCCESS",
            request_metadata={"distributor_id": distributor_id},
            response_metadata={"ai_pricing_source": saved.ai_pricing_source},
        )
        return saved

    # ----------------------------------------------------- Cost Math Helpers
    @staticmethod
    def calculate_ai_cost(
        *,
        assumptions: CostAssumptions,
        audio_input_seconds: float,
        audio_output_seconds: float,
        input_tokens: int,
        output_tokens: int,
    ) -> tuple[Decimal, Decimal, bool]:
        """Compute `(measured_ai_cost_usd, estimated_ai_cost_usd, has_measured_usage)`.

        Vertex AI `usage_metadata` token counts include both text/prompt/tool tokens and
        native audio tokens (~25 tokens/sec). To avoid double-counting:
        - Partition measured `input_tokens` into audio-input tokens (capped at `input_tokens`)
          and text/prompt/tool input tokens (remainder).
        - Partition measured `output_tokens` into audio-output tokens (capped at `output_tokens`)
          and text/tool output tokens (remainder).
        - If real audio duration was recorded without token metadata, compute `estimated_ai_cost_usd`
          from audio seconds × `ai_audio_tokens_per_second`.
        """
        tps = Decimal(assumptions.ai_audio_tokens_per_second)
        audio_in_est_tokens = int(round(max(0.0, audio_input_seconds) * float(tps)))
        audio_out_est_tokens = int(round(max(0.0, audio_output_seconds) * float(tps)))

        if input_tokens > 0 or output_tokens > 0:
            audio_in_tok = min(input_tokens, audio_in_est_tokens)
            text_in_tok = max(0, input_tokens - audio_in_tok)
            audio_out_tok = min(output_tokens, audio_out_est_tokens)
            text_out_tok = max(0, output_tokens - audio_out_tok)

            in_cost = (
                Decimal(text_in_tok) * assumptions.ai_text_input_rate_per_1m_usd
                + Decimal(audio_in_tok) * assumptions.ai_audio_input_rate_per_1m_usd
            ) / MILLION
            out_cost = (
                Decimal(text_out_tok) * assumptions.ai_text_output_rate_per_1m_usd
                + Decimal(audio_out_tok) * assumptions.ai_audio_output_rate_per_1m_usd
            ) / MILLION
            return _q6(in_cost + out_cost), Decimal("0.000000"), True

        if audio_input_seconds > 0.0 or audio_output_seconds > 0.0:
            in_cost = (Decimal(audio_in_est_tokens) * assumptions.ai_audio_input_rate_per_1m_usd) / MILLION
            out_cost = (Decimal(audio_out_est_tokens) * assumptions.ai_audio_output_rate_per_1m_usd) / MILLION
            return Decimal("0.000000"), _q6(in_cost + out_cost), False

        return Decimal("0.000000"), Decimal("0.000000"), False

    @staticmethod
    def calculate_infrastructure_cost(
        *,
        assumptions: CostAssumptions,
        retry_count: int = 0,
    ) -> Decimal:
        base = (
            assumptions.cloud_run_cost_per_txn_usd
            + assumptions.firestore_ops_cost_per_txn_usd
            + assumptions.bigquery_ops_cost_per_txn_usd
            + assumptions.erp_api_overhead_per_txn_usd
        )
        multiplier = Decimal("1") + (Decimal(max(0, retry_count)) * assumptions.retry_infra_overhead_multiplier)
        return _q6(base * multiplier)

    @staticmethod
    def calculate_hitl_human_cost(
        *,
        assumptions: CostAssumptions,
        include_hitl_review: bool = False,
        include_failed_recovery: bool = False,
    ) -> Decimal:
        total = Decimal("0")
        if include_hitl_review:
            total += (assumptions.manager_hourly_wage_usd * assumptions.hitl_review_minutes_per_exception) / SIXTY
        if include_failed_recovery:
            total += (assumptions.manual_staff_hourly_wage_usd * assumptions.failed_recovery_minutes) / SIXTY
        return _q6(total)

    @staticmethod
    def calculate_manual_cost_per_txn(assumptions: CostAssumptions) -> Decimal:
        return _q6(
            (assumptions.manual_staff_hourly_wage_usd * assumptions.manual_processing_minutes_per_txn) / SIXTY
        )

    # ------------------------------------------------- BigQuery Cost Metering
    def _find_session_for_transaction(
        self,
        *,
        transaction: Transaction,
        explicit_session: AgentSession | None = None,
    ) -> AgentSession | None:
        if explicit_session is not None:
            return explicit_session
        try:
            sessions = self._persistence.operational.list_sessions(
                user_id=transaction.representative_id, limit=25
            )
            for s in sessions:
                if s.current_transaction_id == transaction.id:
                    return s
        except Exception as exc:
            logger.debug("Could not resolve linked agent session for txn %s: %s", transaction.id, exc)
        return None

    def record_transaction_commit_cost(
        self,
        *,
        transaction: Transaction,
        distributor_id: str,
        session: AgentSession | None = None,
        failed: bool = False,
    ) -> TransactionUsageCost | None:
        """Persist a TransactionUsageCost record into BigQuery upon ERP commit or failure.

        Never raises to callers so financial commits cannot fail due to telemetry issues.
        """
        try:
            assumptions = self.get_assumptions(distributor_id)
            linked_session = self._find_session_for_transaction(
                transaction=transaction, explicit_session=session
            )
            telemetry = (
                linked_session.context_metadata.get("usage_telemetry", {})
                if linked_session is not None
                else {}
            )

            audio_in_s = float(telemetry.get("audio_input_seconds") or 0.0)
            audio_out_s = float(telemetry.get("audio_output_seconds") or 0.0)
            input_tokens = int(telemetry.get("input_tokens") or 0)
            output_tokens = int(telemetry.get("output_tokens") or 0)
            retry_count = int(telemetry.get("retry_count") or 0) + (1 if failed else 0)
            model_id = str(
                telemetry.get("model_identifier")
                or (self._settings.gemini_live_model if linked_session else "rest_direct_no_ai")
            )

            measured_ai, estimated_ai, has_measured_ai = self.calculate_ai_cost(
                assumptions=assumptions,
                audio_input_seconds=audio_in_s,
                audio_output_seconds=audio_out_s,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )
            infra_cost = self.calculate_infrastructure_cost(
                assumptions=assumptions, retry_count=retry_count
            )
            human_cost = self.calculate_hitl_human_cost(
                assumptions=assumptions,
                include_hitl_review=False,
                include_failed_recovery=failed,
            )
            total_cost = _q6(measured_ai + estimated_ai + infra_cost + human_cost)

            if has_measured_ai:
                m_type = MeasurementType.MIXED
                pricing_source = f"{assumptions.ai_pricing_source} [AI=MEASURED, Infra/Ops=ESTIMATED]"
            else:
                m_type = MeasurementType.ESTIMATED
                pricing_source = "Admin-configured infra/operational estimates [No Gemini Live audio/tokens]"

            record = TransactionUsageCost(
                transaction_id=transaction.id,
                session_id=linked_session.id if linked_session else None,
                ai_model_identifier=model_id,
                audio_input_seconds=round(audio_in_s, 3),
                audio_output_seconds=round(audio_out_s, 3),
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                retry_count=retry_count,
                measured_ai_cost_usd=measured_ai,
                estimated_ai_cost_usd=estimated_ai,
                infrastructure_cost_usd=infra_cost,
                human_handling_cost_usd=human_cost,
                total_estimated_cost_usd=total_cost,
                currency="USD",
                pricing_source=pricing_source[:255],
                measurement_type=m_type,
            )
            return self._persistence.analytics.append_usage_cost(record)
        except Exception as exc:
            logger.warning(
                "Non-fatal error persisting TransactionUsageCost for %s: %s",
                transaction.id,
                exc,
            )
            return None

    def record_hitl_decision_cost(
        self,
        *,
        exception: HITLException,
        distributor_id: str,
    ) -> TransactionUsageCost | None:
        """Persist attributable manager review cost in BigQuery when HITL is approved or rejected.

        Records ONLY `human_handling_cost_usd` (zero AI tokens/infra) so per-transaction rollups
        never double-count AI or infrastructure costs when the transaction is later committed.
        """
        try:
            assumptions = self.get_assumptions(distributor_id)
            human_cost = self.calculate_hitl_human_cost(
                assumptions=assumptions,
                include_hitl_review=True,
                include_failed_recovery=False,
            )
            record = TransactionUsageCost(
                transaction_id=exception.transaction_id,
                session_id=None,
                ai_model_identifier="human_hitl_review",
                audio_input_seconds=0.0,
                audio_output_seconds=0.0,
                input_tokens=0,
                output_tokens=0,
                retry_count=0,
                measured_ai_cost_usd=Decimal("0.000000"),
                estimated_ai_cost_usd=Decimal("0.000000"),
                infrastructure_cost_usd=Decimal("0.000000"),
                human_handling_cost_usd=human_cost,
                total_estimated_cost_usd=human_cost,
                currency="USD",
                pricing_source=(
                    f"Admin-configured manager HITL review estimate "
                    f"({assumptions.hitl_review_minutes_per_exception}m @ ${assumptions.manager_hourly_wage_usd}/hr)"
                )[:255],
                measurement_type=MeasurementType.ESTIMATED,
            )
            return self._persistence.analytics.append_usage_cost(record)
        except Exception as exc:
            logger.warning(
                "Non-fatal error persisting HITL review cost for txn %s: %s",
                exception.transaction_id,
                exc,
            )
            return None

    # --------------------------------------------------- Rollup & Aggregation
    def _load_distributor_transactions(
        self,
        *,
        distributor_id: str,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 500,
    ) -> list[Transaction]:
        users = self._persistence.operational.list_users(distributor_id=distributor_id)
        dist_user_ids = {u.id for u in users}
        txns = self._persistence.operational.list_transactions(limit=limit)
        filtered = [t for t in txns if t.representative_id in dist_user_ids]
        if start_time is not None:
            filtered = [t for t in filtered if t.created_at >= start_time]
        if end_time is not None:
            filtered = [t for t in filtered if t.created_at <= end_time]
        return filtered

    def _effective_row_costs(
        self,
        rec: TransactionUsageCost,
        assumptions: CostAssumptions,
    ) -> tuple[Decimal, Decimal, Decimal, Decimal]:
        """Return `(measured_ai, estimated_ai, infra, human)` applying active rates if recorded at $0."""
        if rec.ai_model_identifier == "human_hitl_review":
            human = (
                rec.human_handling_cost_usd
                if rec.human_handling_cost_usd > Decimal("0")
                else self.calculate_hitl_human_cost(assumptions=assumptions, include_hitl_review=True)
            )
            return Decimal("0.000000"), Decimal("0.000000"), Decimal("0.000000"), human

        measured_ai = rec.measured_ai_cost_usd
        estimated_ai = rec.estimated_ai_cost_usd
        if measured_ai == Decimal("0") and estimated_ai == Decimal("0") and (
            rec.input_tokens > 0
            or rec.output_tokens > 0
            or rec.audio_input_seconds > 0.0
            or rec.audio_output_seconds > 0.0
        ):
            measured_ai, estimated_ai, _ = self.calculate_ai_cost(
                assumptions=assumptions,
                audio_input_seconds=rec.audio_input_seconds,
                audio_output_seconds=rec.audio_output_seconds,
                input_tokens=rec.input_tokens,
                output_tokens=rec.output_tokens,
            )

        infra = (
            rec.infrastructure_cost_usd
            if rec.infrastructure_cost_usd > Decimal("0")
            else self.calculate_infrastructure_cost(assumptions=assumptions, retry_count=rec.retry_count)
        )
        return measured_ai, estimated_ai, infra, rec.human_handling_cost_usd

    def _rollup_costs_by_transaction(
        self,
        records: list[TransactionUsageCost],
        assumptions: CostAssumptions,
    ) -> dict[str, dict[str, Any]]:
        grouped: dict[str, list[TransactionUsageCost]] = defaultdict(list)
        for rec in records:
            grouped[rec.transaction_id].append(rec)

        rolled: dict[str, dict[str, Any]] = {}
        for txn_id, items in grouped.items():
            audio_in = round(sum(r.audio_input_seconds for r in items), 3)
            audio_out = round(sum(r.audio_output_seconds for r in items), 3)
            in_tok = sum(r.input_tokens for r in items)
            out_tok = sum(r.output_tokens for r in items)
            retries = sum(r.retry_count for r in items)
            measured_ai = Decimal("0")
            estimated_ai = Decimal("0")
            infra = Decimal("0")
            human = Decimal("0")
            for r in items:
                m_ai, e_ai, inf, hum = self._effective_row_costs(r, assumptions)
                measured_ai += m_ai
                estimated_ai += e_ai
                infra += inf
                human += hum
            measured_ai = _q6(measured_ai)
            estimated_ai = _q6(estimated_ai)
            infra = _q6(infra)
            human = _q6(human)
            total = _q6(measured_ai + estimated_ai + infra + human)

            models = sorted(
                {r.ai_model_identifier for r in items if r.ai_model_identifier != "human_hitl_review"}
            )
            has_measured = measured_ai > Decimal("0") or in_tok > 0 or out_tok > 0
            has_estimated = (estimated_ai + infra + human) > Decimal("0")
            if has_measured and has_estimated:
                m_type = MeasurementType.MIXED.value
            elif has_measured:
                m_type = MeasurementType.MEASURED.value
            else:
                m_type = MeasurementType.ESTIMATED.value

            rolled[txn_id] = {
                "transaction_id": txn_id,
                "session_id": next((r.session_id for r in items if r.session_id), None),
                "ai_model_identifier": models[0] if models else items[0].ai_model_identifier,
                "audio_input_seconds": audio_in,
                "audio_output_seconds": audio_out,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "retry_count": retries,
                "measured_ai_cost_usd": measured_ai,
                "estimated_ai_cost_usd": estimated_ai,
                "infrastructure_cost_usd": infra,
                "human_handling_cost_usd": human,
                "total_estimated_cost_usd": total,
                "measurement_type": m_type,
                "pricing_sources": sorted({r.pricing_source for r in items}),
                "record_count": len(items),
                "latest_at": max(r.created_at for r in items),
            }
        return rolled

    # ---------------------------------------------------- Analytics Endpoints
    def get_overview(
        self,
        *,
        user: User,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> dict[str, Any]:
        assumptions = self.get_assumptions(user.assigned_distributor)
        txns = self._load_distributor_transactions(
            distributor_id=user.assigned_distributor,
            start_time=start_time,
            end_time=end_time,
        )
        txn_ids = {t.id for t in txns}
        all_cost_rows = self._persistence.analytics.query_usage_costs(
            start_time=start_time, end_time=end_time, limit=1000
        )
        scoped_rows = [r for r in all_cost_rows if r.transaction_id in txn_ids]
        rolled = self._rollup_costs_by_transaction(scoped_rows, assumptions)

        status_counts: dict[str, int] = defaultdict(int)
        total_cash_inr = Decimal("0.00")
        total_returns_inr = Decimal("0.00")
        for t in txns:
            status_counts[t.transaction_status.value] += 1
            if t.transaction_status == TransactionStatus.COMPLETED:
                total_cash_inr += t.cash_received
                total_returns_inr += t.return_amount

        hitl_list = self._persistence.operational.list_hitl_exceptions(limit=500)
        scoped_hitl = [e for e in hitl_list if e.transaction_id in txn_ids]
        hitl_txn_ids = {e.transaction_id for e in scoped_hitl}

        total_txns = len(txns)
        completed_txns = status_counts.get(TransactionStatus.COMPLETED.value, 0)
        hitl_count = len(hitl_txn_ids)
        straight_through_count = sum(
            1
            for t in txns
            if t.transaction_status == TransactionStatus.COMPLETED and t.id not in hitl_txn_ids
        )

        metered_count = len(rolled)
        total_measured_ai = _q6(sum((v["measured_ai_cost_usd"] for v in rolled.values()), Decimal("0")))
        total_estimated_ai = _q6(sum((v["estimated_ai_cost_usd"] for v in rolled.values()), Decimal("0")))
        total_infra = _q6(sum((v["infrastructure_cost_usd"] for v in rolled.values()), Decimal("0")))
        total_human = _q6(sum((v["human_handling_cost_usd"] for v in rolled.values()), Decimal("0")))
        total_cost = _q6(total_measured_ai + total_estimated_ai + total_infra + total_human)

        avg_cost_usd = _q6(total_cost / Decimal(metered_count)) if metered_count > 0 else Decimal("0.000000")
        manual_cost_per_txn = self.calculate_manual_cost_per_txn(assumptions)
        total_manual_baseline = _q6(manual_cost_per_txn * Decimal(metered_count))
        estimated_net_savings_usd = _q6(total_manual_baseline - total_cost)

        return {
            "distributor_id": user.assigned_distributor,
            "persistence_mode": self._persistence.mode,
            "total_transactions": total_txns,
            "completed_transactions": completed_txns,
            "transactions_metered": metered_count,
            "status_breakdown": dict(status_counts),
            "total_cash_collected_inr": str(_q2(total_cash_inr)),
            "total_returns_inr": str(_q2(total_returns_inr)),
            "hitl_exception_count": len(scoped_hitl),
            "straight_through_rate_pct": round((straight_through_count / completed_txns) * 100.0, 2)
            if completed_txns > 0
            else 0.0,
            "hitl_escalation_rate_pct": round((hitl_count / total_txns) * 100.0, 2)
            if total_txns > 0
            else 0.0,
            "costs_usd": {
                "total_measured_ai_cost_usd": str(total_measured_ai),
                "total_estimated_ai_cost_usd": str(total_estimated_ai),
                "total_infrastructure_cost_usd": str(total_infra),
                "total_human_handling_cost_usd": str(total_human),
                "total_automated_cost_usd": str(total_cost),
                "avg_cost_per_metered_txn_usd": str(avg_cost_usd),
                "avg_cost_per_metered_txn_inr": str(_q2(avg_cost_usd * assumptions.usd_to_inr_rate)),
                "estimated_manual_baseline_usd": str(total_manual_baseline),
                "estimated_net_savings_usd": str(estimated_net_savings_usd),
                "estimated_net_savings_inr": str(_q2(estimated_net_savings_usd * assumptions.usd_to_inr_rate)),
            },
            "generated_at": utc_now().isoformat(),
        }

    def get_transaction_analytics(
        self,
        *,
        user: User,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        assumptions = self.get_assumptions(user.assigned_distributor)
        manual_cost = self.calculate_manual_cost_per_txn(assumptions)
        txns = self._load_distributor_transactions(
            distributor_id=user.assigned_distributor,
            start_time=start_time,
            end_time=end_time,
            limit=limit,
        )
        txn_ids = {t.id for t in txns}
        all_cost_rows = self._persistence.analytics.query_usage_costs(
            start_time=start_time, end_time=end_time, limit=1000
        )
        scoped_rows = [r for r in all_cost_rows if r.transaction_id in txn_ids]
        rolled = self._rollup_costs_by_transaction(scoped_rows, assumptions)

        daily_buckets: dict[str, dict[str, Any]] = {}
        items: list[dict[str, Any]] = []
        for t in txns:
            c = rolled.get(t.id)
            day_key = t.created_at.strftime("%Y-%m-%d")
            bucket = daily_buckets.setdefault(
                day_key,
                {
                    "date": day_key,
                    "transactions": 0,
                    "completed": 0,
                    "cash_collected_inr": Decimal("0.00"),
                    "total_cost_usd": Decimal("0.000000"),
                    "estimated_savings_usd": Decimal("0.000000"),
                },
            )
            bucket["transactions"] += 1
            if t.transaction_status == TransactionStatus.COMPLETED:
                bucket["completed"] += 1
                bucket["cash_collected_inr"] += t.cash_received

            if c is not None:
                savings_usd = _q6(manual_cost - c["total_estimated_cost_usd"])
                bucket["total_cost_usd"] += c["total_estimated_cost_usd"]
                bucket["estimated_savings_usd"] += savings_usd
                items.append(
                    {
                        "transaction_id": t.id,
                        "retailer_id": t.retailer_id,
                        "transaction_type": t.transaction_type.value,
                        "transaction_status": t.transaction_status.value,
                        "cash_received_inr": str(t.cash_received),
                        "return_amount_inr": str(t.return_amount),
                        "external_erp_transaction_id": t.external_erp_transaction_id,
                        "metered": True,
                        "measurement_type": c["measurement_type"],
                        "ai_model_identifier": c["ai_model_identifier"],
                        "audio_input_seconds": c["audio_input_seconds"],
                        "audio_output_seconds": c["audio_output_seconds"],
                        "input_tokens": c["input_tokens"],
                        "output_tokens": c["output_tokens"],
                        "measured_ai_cost_usd": str(c["measured_ai_cost_usd"]),
                        "estimated_ai_cost_usd": str(c["estimated_ai_cost_usd"]),
                        "infrastructure_cost_usd": str(c["infrastructure_cost_usd"]),
                        "human_handling_cost_usd": str(c["human_handling_cost_usd"]),
                        "total_estimated_cost_usd": str(c["total_estimated_cost_usd"]),
                        "total_estimated_cost_inr": str(
                            _q2(c["total_estimated_cost_usd"] * assumptions.usd_to_inr_rate)
                        ),
                        "manual_baseline_cost_usd": str(manual_cost),
                        "net_savings_usd": str(savings_usd),
                        "pricing_sources": c["pricing_sources"],
                        "created_at": t.created_at.isoformat(),
                    }
                )
            else:
                items.append(
                    {
                        "transaction_id": t.id,
                        "retailer_id": t.retailer_id,
                        "transaction_type": t.transaction_type.value,
                        "transaction_status": t.transaction_status.value,
                        "cash_received_inr": str(t.cash_received),
                        "return_amount_inr": str(t.return_amount),
                        "external_erp_transaction_id": t.external_erp_transaction_id,
                        "metered": False,
                        "measurement_type": None,
                        "created_at": t.created_at.isoformat(),
                    }
                )

        daily_trend = [
            {
                "date": v["date"],
                "transactions": v["transactions"],
                "completed": v["completed"],
                "cash_collected_inr": str(_q2(v["cash_collected_inr"])),
                "total_cost_usd": str(_q6(v["total_cost_usd"])),
                "estimated_savings_usd": str(_q6(v["estimated_savings_usd"])),
            }
            for _, v in sorted(daily_buckets.items())
        ]

        return {
            "distributor_id": user.assigned_distributor,
            "count": len(items),
            "metered_count": sum(1 for i in items if i["metered"]),
            "daily_trend": daily_trend,
            "transactions": items,
        }

    def get_agent_usage(
        self,
        *,
        user: User,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> dict[str, Any]:
        assumptions = self.get_assumptions(user.assigned_distributor)
        users = self._persistence.operational.list_users(distributor_id=user.assigned_distributor)
        dist_user_ids = {u.id for u in users}
        sessions = [
            s
            for s in self._persistence.operational.list_sessions(limit=500)
            if s.user_id in dist_user_ids
        ]
        if start_time is not None:
            sessions = [s for s in sessions if s.created_at >= start_time]
        if end_time is not None:
            sessions = [s for s in sessions if s.created_at <= end_time]

        txns = self._load_distributor_transactions(
            distributor_id=user.assigned_distributor,
            start_time=start_time,
            end_time=end_time,
        )
        txn_ids = {t.id for t in txns}
        cost_rows = [
            r
            for r in self._persistence.analytics.query_usage_costs(
                start_time=start_time, end_time=end_time, limit=1000
            )
            if r.transaction_id in txn_ids and r.ai_model_identifier != "human_hitl_review"
        ]

        total_audio_in = round(sum(r.audio_input_seconds for r in cost_rows), 3)
        total_audio_out = round(sum(r.audio_output_seconds for r in cost_rows), 3)
        total_in_tokens = sum(r.input_tokens for r in cost_rows)
        total_out_tokens = sum(r.output_tokens for r in cost_rows)
        total_retries = sum(r.retry_count for r in cost_rows)
        total_measured_ai_cost = Decimal("0")

        session_interruptions = 0
        session_tool_calls = 0
        for s in sessions:
            tel = s.context_metadata.get("usage_telemetry") or {}
            session_interruptions += int(tel.get("interruption_count") or 0)
            session_tool_calls += int(tel.get("tool_call_count") or 0)

        by_model: dict[str, dict[str, Any]] = {}
        for r in cost_rows:
            eff_ai, _, _, _ = self._effective_row_costs(r, assumptions)
            total_measured_ai_cost += eff_ai
            m = by_model.setdefault(
                r.ai_model_identifier,
                {
                    "model_identifier": r.ai_model_identifier,
                    "records": 0,
                    "audio_input_seconds": 0.0,
                    "audio_output_seconds": 0.0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "retry_count": 0,
                    "measured_ai_cost_usd": Decimal("0.000000"),
                },
            )
            m["records"] += 1
            m["audio_input_seconds"] = round(m["audio_input_seconds"] + r.audio_input_seconds, 3)
            m["audio_output_seconds"] = round(m["audio_output_seconds"] + r.audio_output_seconds, 3)
            m["input_tokens"] += r.input_tokens
            m["output_tokens"] += r.output_tokens
            m["retry_count"] += r.retry_count
            m["measured_ai_cost_usd"] = _q6(m["measured_ai_cost_usd"] + eff_ai)
        total_measured_ai_cost = _q6(total_measured_ai_cost)

        model_breakdown = [
            {**v, "measured_ai_cost_usd": str(v["measured_ai_cost_usd"])}
            for v in by_model.values()
        ]
        n = len(cost_rows)
        return {
            "distributor_id": user.assigned_distributor,
            "measurement_type": MeasurementType.MEASURED.value,
            "total_sessions": len(sessions),
            "metered_ai_transactions": n,
            "total_audio_input_seconds": total_audio_in,
            "total_audio_output_seconds": total_audio_out,
            "total_input_tokens": total_in_tokens,
            "total_output_tokens": total_out_tokens,
            "total_tokens": total_in_tokens + total_out_tokens,
            "total_retries": total_retries,
            "total_barge_in_interruptions": session_interruptions,
            "total_tool_calls": session_tool_calls,
            "total_measured_ai_cost_usd": str(total_measured_ai_cost),
            "avg_tokens_per_metered_txn": round((total_in_tokens + total_out_tokens) / n, 1) if n > 0 else 0.0,
            "avg_audio_seconds_per_metered_txn": round((total_audio_in + total_audio_out) / n, 2) if n > 0 else 0.0,
            "by_model": model_breakdown,
        }

    def get_unit_economics(
        self,
        *,
        user: User,
        daily_volumes: list[int] | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> dict[str, Any]:
        """Full Evaluator Priority 3 unit economics & multi-volume projection report."""
        assumptions = self.get_assumptions(user.assigned_distributor)
        volumes = daily_volumes or [100, 500, 1000, 5000]

        txns = self._load_distributor_transactions(
            distributor_id=user.assigned_distributor,
            start_time=start_time,
            end_time=end_time,
        )
        txn_ids = {t.id for t in txns}
        all_rows = self._persistence.analytics.query_usage_costs(
            start_time=start_time, end_time=end_time, limit=1000
        )
        scoped_rows = [r for r in all_rows if r.transaction_id in txn_ids]
        rolled = self._rollup_costs_by_transaction(scoped_rows, assumptions)

        metered_n = len(rolled)
        total_measured_ai = _q6(sum((v["measured_ai_cost_usd"] for v in rolled.values()), Decimal("0")))
        total_estimated_ai = _q6(sum((v["estimated_ai_cost_usd"] for v in rolled.values()), Decimal("0")))
        total_infra = _q6(sum((v["infrastructure_cost_usd"] for v in rolled.values()), Decimal("0")))
        total_human = _q6(sum((v["human_handling_cost_usd"] for v in rolled.values()), Decimal("0")))
        total_auto = _q6(total_measured_ai + total_estimated_ai + total_infra + total_human)

        manual_cost_per_txn = self.calculate_manual_cost_per_txn(assumptions)
        time_saved_min = _q2(
            assumptions.manual_processing_minutes_per_txn - assumptions.automated_processing_minutes_per_txn
        )

        # Determine unit costs for volume scaling:
        # Use REAL observed averages when BigQuery records exist; otherwise fall back to
        # transparently labeled baseline model assumptions (never presented as measured!).
        if metered_n > 0:
            data_basis = "OBSERVED_BIGQUERY_RECORDS"
            avg_ai_per_txn = _q6((total_measured_ai + total_estimated_ai) / Decimal(metered_n))
            avg_infra_per_txn = _q6(total_infra / Decimal(metered_n))
            avg_human_per_txn = _q6(total_human / Decimal(metered_n))
            avg_auto_per_txn = _q6(total_auto / Decimal(metered_n))
            ai_basis_tag = (
                MeasurementType.MEASURED.value
                if total_measured_ai > Decimal("0")
                else MeasurementType.ESTIMATED.value
            )
        else:
            data_basis = "MODEL_ASSUMPTIONS_ONLY"
            # Transparent model baseline: ~2,700 in / ~280 out tokens (~6s audio in, ~6s out) + 10% HITL rate
            est_ai, _, _ = self.calculate_ai_cost(
                assumptions=assumptions,
                audio_input_seconds=6.0,
                audio_output_seconds=6.0,
                input_tokens=2700,
                output_tokens=280,
            )
            avg_ai_per_txn = est_ai
            avg_infra_per_txn = self.calculate_infrastructure_cost(assumptions=assumptions, retry_count=0)
            avg_human_per_txn = _q6(
                self.calculate_hitl_human_cost(assumptions=assumptions, include_hitl_review=True)
                * Decimal("0.10")
            )
            avg_auto_per_txn = _q6(avg_ai_per_txn + avg_infra_per_txn + avg_human_per_txn)
            ai_basis_tag = MeasurementType.ESTIMATED.value

        savings_per_txn_usd = _q6(manual_cost_per_txn - avg_auto_per_txn)
        cost_reduction_pct = (
            float(_q2((savings_per_txn_usd / manual_cost_per_txn) * Decimal("100")))
            if manual_cost_per_txn > Decimal("0")
            else 0.0
        )

        breakeven_monthly_txns = (
            int((assumptions.monthly_fixed_operating_cost_usd / savings_per_txn_usd).to_integral_value(rounding=ROUND_HALF_UP))
            if savings_per_txn_usd > Decimal("0")
            else None
        )

        volume_projections: list[dict[str, Any]] = []
        working_days = Decimal(assumptions.working_days_per_month)
        fx = assumptions.usd_to_inr_rate
        for daily_v in volumes:
            daily_dec = Decimal(daily_v)
            monthly_txns = int(daily_dec * working_days)
            monthly_dec = Decimal(monthly_txns)

            m_ai = _q2(avg_ai_per_txn * monthly_dec)
            m_infra = _q2(avg_infra_per_txn * monthly_dec)
            m_hitl = _q2(avg_human_per_txn * monthly_dec)
            m_fixed = _q2(assumptions.monthly_fixed_operating_cost_usd)
            m_total_auto = _q2(m_ai + m_infra + m_hitl + m_fixed)
            m_manual = _q2(manual_cost_per_txn * monthly_dec)
            m_gross_savings = _q2(savings_per_txn_usd * monthly_dec)
            m_net_benefit = _q2(m_gross_savings - m_fixed)
            daily_net_savings = _q2(m_net_benefit / working_days)
            roi_pct = (
                float(_q2((m_net_benefit / m_total_auto) * Decimal("100")))
                if m_total_auto > Decimal("0")
                else 0.0
            )
            volume_projections.append(
                {
                    "daily_transactions": daily_v,
                    "monthly_transactions": monthly_txns,
                    "monthly_ai_cost_usd": str(m_ai),
                    "monthly_infra_cost_usd": str(m_infra),
                    "monthly_human_hitl_cost_usd": str(m_hitl),
                    "monthly_fixed_cost_usd": str(m_fixed),
                    "total_monthly_operating_cost_usd": str(m_total_auto),
                    "total_monthly_operating_cost_inr": str(_q2(m_total_auto * fx)),
                    "monthly_manual_baseline_cost_usd": str(m_manual),
                    "monthly_gross_savings_usd": str(m_gross_savings),
                    "daily_net_benefit_usd": str(daily_net_savings),
                    "monthly_net_benefit_usd": str(m_net_benefit),
                    "monthly_net_benefit_inr": str(_q2(m_net_benefit * fx)),
                    "roi_pct": roi_pct,
                    "measurement_type": MeasurementType.ESTIMATED.value,
                }
            )

        return {
            "distributor_id": user.assigned_distributor,
            "persistence_mode": self._persistence.mode,
            "data_basis": data_basis,
            "transactions_metered": metered_n,
            "observed_totals": {
                "measurement_type": MeasurementType.MIXED.value if metered_n > 0 else MeasurementType.ESTIMATED.value,
                "total_measured_ai_cost_usd": str(total_measured_ai),
                "total_estimated_ai_cost_usd": str(total_estimated_ai),
                "total_infrastructure_cost_usd": str(total_infra),
                "total_human_handling_cost_usd": str(total_human),
                "total_automated_cost_usd": str(total_auto),
                "total_automated_cost_inr": str(_q2(total_auto * fx)),
            },
            "per_transaction_economics": {
                "ai_cost_usd": str(avg_ai_per_txn),
                "ai_cost_measurement_type": ai_basis_tag,
                "infrastructure_cost_usd": str(avg_infra_per_txn),
                "infrastructure_cost_measurement_type": MeasurementType.ESTIMATED.value,
                "human_handling_cost_usd": str(avg_human_per_txn),
                "human_handling_cost_measurement_type": MeasurementType.ESTIMATED.value,
                "total_automated_cost_usd": str(avg_auto_per_txn),
                "total_automated_cost_inr": str(_q2(avg_auto_per_txn * fx)),
                "manual_processing_minutes": str(assumptions.manual_processing_minutes_per_txn),
                "automated_processing_minutes": str(assumptions.automated_processing_minutes_per_txn),
                "time_saved_minutes_per_txn": str(time_saved_min),
                "manual_cost_per_txn_usd": str(manual_cost_per_txn),
                "manual_cost_per_txn_inr": str(_q2(manual_cost_per_txn * fx)),
                "manual_cost_measurement_type": MeasurementType.ESTIMATED.value,
                "savings_per_txn_usd": str(savings_per_txn_usd),
                "savings_per_txn_inr": str(_q2(savings_per_txn_usd * fx)),
                "cost_reduction_pct": cost_reduction_pct,
                "breakeven_monthly_transactions": breakeven_monthly_txns,
            },
            "volume_projections": volume_projections,
            "assumptions": assumptions.model_dump(mode="json"),
            "transparency_disclosures": [
                "AI audio duration (seconds) and token counts are MEASURED directly from Vertex AI Gemini Live usage_metadata.",
                "AI USD costs apply admin-configurable published Vertex AI Gemini 2.5 Flash Live token rates without double-counting audio vs total tokens.",
                "Cloud Run, Firestore, BigQuery, Odoo API overhead, HITL manager review time, and manual paper-khaata baseline costs are transparently ESTIMATED and editable by Distributor Administrators via PATCH /api/v1/admin/cost-assumptions.",
                (
                    "Observed per-transaction unit averages are derived from real BigQuery transaction_usage_costs records."
                    if metered_n > 0
                    else "Zero metered transactions exist yet for this distributor; volume projections currently use MODEL_ASSUMPTIONS_ONLY until live transactions are committed."
                ),
            ],
            "generated_at": utc_now().isoformat(),
        }
