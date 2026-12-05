"""CLI utility to create or update an authenticated KhaataVoice user in Firestore (or SQLite test DB).

Passwords are hashed with Argon2id and never hardcoded in source control.

Example:
    python backend/scripts/bootstrap_user.py \
        --email admin@distributor.in \
        --name "Distributor Admin" \
        --role DISTRIBUTOR_ADMIN \
        --distributor dist_01 \
        --password "<your-strong-password>"
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings
from app.models.entities import User
from app.models.enums import UserRole, UserStatus
from app.persistence.factory import create_persistence_bundle
from app.security.passwords import hash_password


def main() -> int:
    parser = argparse.ArgumentParser(description="Bootstrap or update a KhaataVoice user.")
    parser.add_argument("--email", required=True, help="User email address")
    parser.add_argument("--name", required=True, help="Full display name")
    parser.add_argument(
        "--role",
        required=True,
        choices=[r.value for r in UserRole],
        help="RBAC role",
    )
    parser.add_argument("--distributor", default="dist_default", help="Assigned distributor ID")
    parser.add_argument(
        "--retailers",
        default="",
        help="Comma-separated assigned retailer IDs (for representatives)",
    )
    parser.add_argument(
        "--password",
        default=None,
        help="User password (if omitted, prompts securely without echo)",
    )
    args = parser.parse_args()

    password = args.password or getpass.getpass("Password (min 6 chars): ")
    pw_hash = hash_password(password)
    retailer_ids = [r.strip() for r in args.retailers.split(",") if r.strip()]

    settings = get_settings()
    bundle = create_persistence_bundle(settings)
    bundle.initialize()
    try:
        existing = bundle.operational.get_user_by_email(args.email)
        if existing is not None:
            existing.name = args.name
            existing.role = UserRole(args.role)
            existing.assigned_distributor = args.distributor
            existing.assigned_retailer_ids = retailer_ids
            existing.password_hash = pw_hash
            existing.status = UserStatus.ACTIVE
            saved = bundle.operational.update_user(existing)
            action = "updated"
        else:
            user = User(
                name=args.name,
                email=args.email,
                auth_identifier=f"local:{args.email.lower()}",
                password_hash=pw_hash,
                role=UserRole(args.role),
                status=UserStatus.ACTIVE,
                assigned_distributor=args.distributor,
                assigned_retailer_ids=retailer_ids,
            )
            saved = bundle.operational.create_user(user)
            action = "created"

        print(
            json.dumps(
                {
                    "action": action,
                    "persistence_mode": bundle.mode,
                    "user": {
                        "id": saved.id,
                        "name": saved.name,
                        "email": saved.email,
                        "role": saved.role.value,
                        "status": saved.status.value,
                        "assigned_distributor": saved.assigned_distributor,
                        "assigned_retailer_ids": saved.assigned_retailer_ids,
                    },
                },
                indent=2,
            )
        )
        return 0
    finally:
        bundle.close()


if __name__ == "__main__":
    raise SystemExit(main())
