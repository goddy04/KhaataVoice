"""Reproducible database & BigQuery table initialization script for KhaataVoice.

Usage:
    python backend/scripts/init_db.py

With default DATA_BACKEND=gcp:
- Connects via keyless ADC to Cloud Firestore `(default)` in `khaatavoice-prod`
- Connects via keyless ADC to BigQuery dataset `khaatavoice_audit` (`asia-south1`)
- Auto-creates `audit_events` and `transaction_usage_costs` tables if absent
- Prints structured health verification JSON
"""

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.persistence.factory import create_persistence_bundle


def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level)

    bundle = create_persistence_bundle(settings)
    try:
        bundle.initialize()
        health = bundle.health_check()
        print(json.dumps({"config": settings.public_summary(), "health": health}, indent=2))
        op_ok = health.get("operational", {}).get("status") == "healthy"
        an_ok = health.get("analytics", {}).get("status") == "healthy"
        return 0 if (op_ok and an_ok) else 1
    finally:
        bundle.close()


if __name__ == "__main__":
    raise SystemExit(main())
