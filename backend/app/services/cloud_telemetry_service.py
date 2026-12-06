"""Automatic Live Google Cloud Usage & Telemetry Service.

Reads real cloud consumption automatically using existing keyless ADC permissions
(no `cloudbilling.googleapis.com` or extra IAM roles required):
1. Vertex AI Gemini Live (`MEASURED`): Real tokens & audio seconds across ALL persisted
   `AgentSession` records (including uncommitted/exploratory sessions), priced automatically
   with built-in official Vertex AI Gemini 2.5 Flash Live list rates.
2. BigQuery (`MEASURED` via live `bigquery.Client.list_jobs()`): Real job count,
   `total_bytes_processed`, and `total_bytes_billed` directly from the GCP project.
3. Built-in Google Cloud list pricing table so administrators NEVER have to manually
   enter Vertex AI, Cloud Run, Firestore, or BigQuery unit rates.
"""

from __future__ import annotations

import logging
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.core.config import Settings
from app.models.entities import CostAssumptions, User, utc_now
from app.models.enums import MeasurementType
from app.persistence.interfaces import PersistenceBundle
from app.services.gcp_pricing_catalog import LiveGCPPricingCatalog, LivePricingSnapshot
from app.services.unit_economics_service import UnitEconomicsService

logger = logging.getLogger(__name__)

TIB_BYTES = Decimal(str(1024 ** 4))
BQ_ON_DEMAND_USD_PER_TIB = Decimal("6.25")
USD_MICRO = Decimal("0.000001")
TWO_DP = Decimal("0.01")


def _q6(v: Decimal) -> Decimal:
    return v.quantize(USD_MICRO, rounding=ROUND_HALF_UP)


def _q2(v: Decimal) -> Decimal:
    return v.quantize(TWO_DP, rounding=ROUND_HALF_UP)


class CloudTelemetryService:
    """Automatically reads live GCP Vertex AI & BigQuery usage without manual rate entry."""

    def __init__(self, *, persistence: PersistenceBundle, settings: Settings) -> None:
        self._persistence = persistence
        self._settings = settings

    def _read_live_bigquery_jobs(self, *, bq_usd_per_tib: Decimal = BQ_ON_DEMAND_USD_PER_TIB) -> dict[str, Any]:
        """Read actual BigQuery jobs & bytes billed via existing `bigquery.Client.list_jobs()`."""
        if self._persistence.mode != "GCP_LIVE":
            return {
                "status": "offline_test_mode",
                "measurement_type": MeasurementType.ESTIMATED.value,
                "project": self._settings.google_cloud_project,
                "dataset": self._settings.bigquery_dataset,
                "recent_jobs_sampled": 0,
                "total_bytes_processed": 0,
                "total_bytes_billed": 0,
                "total_mb_billed": 0.0,
                "estimated_query_cost_usd": "0.000000",
                "applied_rate_usd_per_tib": str(bq_usd_per_tib),
                "pricing_note": "Offline SQLite test mode — live BigQuery Jobs API skipped.",
            }

        bq_client = getattr(self._persistence.analytics, "_client", None)
        if bq_client is None or not hasattr(bq_client, "list_jobs"):
            return {
                "status": "unavailable",
                "measurement_type": MeasurementType.ESTIMATED.value,
                "project": self._settings.google_cloud_project,
                "dataset": self._settings.bigquery_dataset,
                "recent_jobs_sampled": 0,
                "total_bytes_processed": 0,
                "total_bytes_billed": 0,
                "total_mb_billed": 0.0,
                "estimated_query_cost_usd": "0.000000",
                "applied_rate_usd_per_tib": str(bq_usd_per_tib),
                "pricing_note": "BigQuery client unavailable.",
            }

        try:
            jobs = list(bq_client.list_jobs(max_results=100))
            bytes_processed = 0
            bytes_billed = 0
            query_jobs = 0
            for job in jobs:
                if getattr(job, "job_type", None) == "query":
                    query_jobs += 1
                    bytes_processed += int(getattr(job, "total_bytes_processed", None) or 0)
                    bytes_billed += int(getattr(job, "total_bytes_billed", None) or 0)

            est_cost = _q6((Decimal(bytes_billed) / TIB_BYTES) * bq_usd_per_tib)
            return {
                "status": "live",
                "measurement_type": MeasurementType.MEASURED.value,
                "project": self._settings.google_cloud_project,
                "dataset": self._settings.bigquery_dataset,
                "location": self._settings.bigquery_location,
                "recent_jobs_sampled": len(jobs),
                "query_jobs_count": query_jobs,
                "total_bytes_processed": bytes_processed,
                "total_bytes_billed": bytes_billed,
                "total_mb_billed": round(bytes_billed / (1024 * 1024), 2),
                "estimated_query_cost_usd": str(est_cost),
                "applied_rate_usd_per_tib": str(bq_usd_per_tib),
                "pricing_note": (
                    f"Priced at live Google Cloud Billing Catalog rate for {self._settings.bigquery_location} "
                    f"(${bq_usd_per_tib}/TiB; first 1 TiB/month is free)."
                ),
            }
        except Exception as exc:
            logger.warning("Non-fatal error reading BigQuery jobs telemetry: %s", exc)
            return {
                "status": "error",
                "measurement_type": MeasurementType.ESTIMATED.value,
                "project": self._settings.google_cloud_project,
                "dataset": self._settings.bigquery_dataset,
                "recent_jobs_sampled": 0,
                "total_bytes_processed": 0,
                "total_bytes_billed": 0,
                "total_mb_billed": 0.0,
                "estimated_query_cost_usd": "0.000000",
                "applied_rate_usd_per_tib": str(bq_usd_per_tib),
                "pricing_note": f"Could not read BigQuery Jobs API: {exc}",
            }

    def get_cloud_telemetry(self, *, user: User, force_refresh: bool = False) -> dict[str, Any]:
        """Aggregate live GCP Billing Catalog rates + Vertex AI (all sessions) + BigQuery Jobs."""
        ue = UnitEconomicsService(persistence=self._persistence, settings=self._settings)
        stored = ue.get_assumptions(user.assigned_distributor)

        # Fetch live Google Cloud SKU prices directly from Cloud Billing Catalog API (keyless ADC)
        live_catalog: LivePricingSnapshot = LiveGCPPricingCatalog.get_live_pricing(
            persistence_mode=self._persistence.mode,
            bigquery_region=self._settings.bigquery_location,
            force_refresh=force_refresh,
        )
        effective_rates = stored.model_copy(
            update={
                "ai_text_input_rate_per_1m_usd": live_catalog.vertex_text_input_per_1m_usd,
                "ai_audio_input_rate_per_1m_usd": live_catalog.vertex_audio_input_per_1m_usd,
                "ai_text_output_rate_per_1m_usd": live_catalog.vertex_text_output_per_1m_usd,
                "ai_audio_output_rate_per_1m_usd": live_catalog.vertex_audio_output_per_1m_usd,
            }
        )

        # 1. Live Vertex AI usage across ALL distributor sessions in Firestore/SQLite
        users = self._persistence.operational.list_users(distributor_id=user.assigned_distributor)
        dist_user_ids = {u.id for u in users}
        sessions = [
            s
            for s in self._persistence.operational.list_sessions(limit=500)
            if s.user_id in dist_user_ids
        ]

        sessions_with_telemetry = 0
        total_audio_in_s = 0.0
        total_audio_out_s = 0.0
        total_in_tokens = 0
        total_out_tokens = 0
        total_interruptions = 0
        total_retries = 0
        total_tool_calls = 0
        total_turns = 0
        total_ai_cost_usd = Decimal("0")

        for s in sessions:
            tel = (s.context_metadata or {}).get("usage_telemetry")
            if not isinstance(tel, dict):
                continue
            aud_in = float(tel.get("audio_input_seconds") or 0.0)
            aud_out = float(tel.get("audio_output_seconds") or 0.0)
            in_tok = int(tel.get("input_tokens") or 0)
            out_tok = int(tel.get("output_tokens") or 0)
            if in_tok > 0 or out_tok > 0 or aud_in > 0.0 or aud_out > 0.0:
                sessions_with_telemetry += 1
            total_audio_in_s += aud_in
            total_audio_out_s += aud_out
            total_in_tokens += in_tok
            total_out_tokens += out_tok
            total_interruptions += int(tel.get("interruption_count") or 0)
            total_retries += int(tel.get("retry_count") or 0)
            total_tool_calls += int(tel.get("tool_call_count") or 0)
            total_turns += int(tel.get("turns_completed") or 0)
            m_cost, e_cost, _ = UnitEconomicsService.calculate_ai_cost(
                assumptions=effective_rates,
                audio_input_seconds=aud_in,
                audio_output_seconds=aud_out,
                input_tokens=in_tok,
                output_tokens=out_tok,
            )
            total_ai_cost_usd += m_cost + e_cost

        total_ai_cost_usd = _q6(total_ai_cost_usd)
        fx = stored.usd_to_inr_rate

        # 2. Live BigQuery Jobs API telemetry priced at live regional SKU rate
        bq_telemetry = self._read_live_bigquery_jobs(
            bq_usd_per_tib=live_catalog.bigquery_analysis_usd_per_tib
        )

        # 3. Live operational entity counts (Firestore/SQLite)
        txns = [
            t
            for t in self._persistence.operational.list_transactions(limit=500)
            if t.representative_id in dist_user_ids
        ]
        policies = self._persistence.operational.list_policy_rules(active_only=False)

        return {
            "distributor_id": user.assigned_distributor,
            "persistence_mode": self._persistence.mode,
            "google_cloud_project": self._settings.google_cloud_project,
            "pricing_mode": live_catalog.source,
            "live_pricing_catalog": live_catalog.to_dict(),
            "vertex_ai_live": {
                "status": "live" if sessions_with_telemetry > 0 else "no_sessions_yet",
                "measurement_type": MeasurementType.MEASURED.value,
                "model": self._settings.gemini_live_model,
                "location": self._settings.google_cloud_location,
                "total_sessions": len(sessions),
                "sessions_with_telemetry": sessions_with_telemetry,
                "total_audio_input_seconds": round(total_audio_in_s, 2),
                "total_audio_output_seconds": round(total_audio_out_s, 2),
                "total_audio_minutes": round((total_audio_in_s + total_audio_out_s) / 60.0, 2),
                "total_input_tokens": total_in_tokens,
                "total_output_tokens": total_out_tokens,
                "total_tokens": total_in_tokens + total_out_tokens,
                "total_turns_completed": total_turns,
                "total_tool_calls": total_tool_calls,
                "total_barge_in_interruptions": total_interruptions,
                "total_retries": total_retries,
                "total_measured_cost_usd": str(total_ai_cost_usd),
                "total_measured_cost_inr": str(_q2(total_ai_cost_usd * fx)),
                "applied_rates_per_1m_usd": {
                    "text_input": str(effective_rates.ai_text_input_rate_per_1m_usd),
                    "audio_input": str(effective_rates.ai_audio_input_rate_per_1m_usd),
                    "text_output": str(effective_rates.ai_text_output_rate_per_1m_usd),
                    "audio_output": str(effective_rates.ai_audio_output_rate_per_1m_usd),
                },
            },
            "bigquery_live": bq_telemetry,
            "firestore_operational": {
                "database": self._settings.firestore_database,
                "users_count": len(users),
                "sessions_count": len(sessions),
                "transactions_count": len(txns),
                "policies_count": len(policies),
            },
            "generated_at": utc_now().isoformat(),
        }
