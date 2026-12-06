"""Read-only live Odoo 19.0 ERP verification CLI (zero writes by default).

Usage:
    python backend/scripts/verify_odoo.py
    python backend/scripts/verify_odoo.py --retailer KV-RET-003
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings
from app.erp.factory import create_erp_adapter


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify live Odoo ERP connectivity and ledger retrieval.")
    parser.add_argument(
        "--retailer",
        default="KV-RET-001",
        help="Retailer code, Odoo partner ID, or name to retrieve live ledger for (default: KV-RET-001)",
    )
    args = parser.parse_args()

    settings = get_settings()
    erp = create_erp_adapter(settings)
    if erp is None:
        print(json.dumps({"error": "Odoo ERP is not configured in .env"}, indent=2))
        return 1

    health = erp.health_check()
    retailers = erp.list_retailers()
    ledger = erp.get_retailer_ledger(args.retailer)

    output = {
        "health": health,
        "retailer_count": len(retailers),
        "retailers": [
            {
                "id": r.id,
                "name": r.name,
                "outstanding_balance": str(r.outstanding_balance),
                "credit_limit": str(r.credit_limit),
                "available_credit": str(r.available_credit),
                "account_status": r.account_status.value,
            }
            for r in retailers
        ],
        "sample_ledger": ledger.model_dump(mode="json"),
    }
    print(json.dumps(output, indent=2))
    return 0 if health.get("status") == "healthy" else 1


if __name__ == "__main__":
    raise SystemExit(main())
