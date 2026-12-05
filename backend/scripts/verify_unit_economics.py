"""Live GCP Firestore + BigQuery Unit Economics Verification Script (F10).

Verifies via keyless ADC (`khaatavoice-prod`):
1. Reading/upserting `cost_assumptions` in live Cloud Firestore (`dist_01`).
2. Querying `khaatavoice_audit.transaction_usage_costs` in live BigQuery (`asia-south1`).
3. Computing the real unit economics & multi-volume projection summary.

Usage:
    python backend/scripts/verify_unit_economics.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings
from app.models.entities import User
from app.models.enums import UserRole
from app.persistence.factory import create_persistence_bundle
from app.services.unit_economics_service import UnitEconomicsService


def main() -> int:
    settings = get_settings()
    persistence = create_persistence_bundle(settings)
    persistence.initialize()
    try:
        svc = UnitEconomicsService(persistence=persistence, settings=settings)
        assumptions = svc.get_assumptions("dist_01")
        # Ensure baseline defaults exist in Firestore without overwriting custom admin edits
        if persistence.operational.get_cost_assumptions("dist_01") is None:
            assumptions = persistence.operational.upsert_cost_assumptions(assumptions)

        probe_admin = User(
            name="Verification Probe",
            email="probe@khaatavoice.in",
            auth_identifier="probe:admin",
            role=UserRole.DISTRIBUTOR_ADMIN,
            assigned_distributor="dist_01",
        )
        report = svc.get_unit_economics(user=probe_admin)
        print(
            json.dumps(
                {
                    "persistence_mode": persistence.mode,
                    "bigquery_dataset": settings.bigquery_dataset,
                    "data_basis": report["data_basis"],
                    "transactions_metered": report["transactions_metered"],
                    "per_transaction_economics": report["per_transaction_economics"],
                    "volume_projections_count": len(report["volume_projections"]),
                    "sample_1000_daily": next(
                        (v for v in report["volume_projections"] if v["daily_transactions"] == 1000),
                        None,
                    ),
                },
                indent=2,
            )
        )
        return 0
    finally:
        persistence.close()


if __name__ == "__main__":
    raise SystemExit(main())
