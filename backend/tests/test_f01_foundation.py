"""Automated unit and integration tests for F01: Project Foundation & Persistence Layer."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from google.api_core.exceptions import NotFound
from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import (
    DuplicateEntityError,
    DuplicateIdempotencyKeyError,
    EntityNotFoundError,
    PersistenceError,
)
from app.core.logging import REDACTED, redact_message, redact_payload
from app.main import create_app
from app.models.entities import (
    AgentSession,
    AuditEvent,
    HITLException,
    PolicyRule,
    Retailer,
    Transaction,
    TransactionConfirmation,
    TransactionUsageCost,
    User,
)
from app.models.enums import (
    AccountStatus,
    ActorType,
    ApprovalRequirement,
    ApprovalStatus,
    ConfirmationStatus,
    MeasurementType,
    PolicyType,
    ReturnType,
    SessionState,
    TransactionStatus,
    TransactionType,
    UserRole,
)
from app.persistence.bigquery_repo import BigQueryAnalyticsRepository
from app.persistence.factory import create_persistence_bundle
from app.persistence.firestore_repo import FirestoreOperationalRepository
from app.persistence.interfaces import PersistenceBundle


# ---------------------------------------------------------------------------
# 1. Configuration & Non-Secret Defaults
# ---------------------------------------------------------------------------
def test_default_settings_use_gcp_vertexai_keyless_adc(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "DATA_BACKEND",
        "GEMINI_PROVIDER",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_CLOUD_LOCATION",
        "FIRESTORE_DATABASE",
        "BIGQUERY_DATASET",
        "BIGQUERY_LOCATION",
    ):
        monkeypatch.delenv(key, raising=False)

    cfg = Settings(_env_file=None)
    assert cfg.data_backend == "gcp"
    assert cfg.persistence_mode_label == "GCP_LIVE"
    assert cfg.gemini_provider == "vertexai"
    assert cfg.google_cloud_project == "khaatavoice-prod"
    assert cfg.google_cloud_location == "us-central1"
    assert cfg.google_cloud_text_location == "global"
    assert cfg.firestore_database == "(default)"
    assert cfg.bigquery_dataset == "khaatavoice_audit"
    assert cfg.bigquery_location == "asia-south1"


def test_public_summary_never_leaks_secrets() -> None:
    cfg = Settings(
        _env_file=None,
        gemini_api_key="super-secret-gemini-key",
        odoo_password="super-secret-odoo-password",
        jwt_secret_key="super-secret-jwt-signing-key",
    )
    summary_text = str(cfg.public_summary())
    assert "super-secret-gemini-key" not in summary_text
    assert "super-secret-odoo-password" not in summary_text
    assert "super-secret-jwt-signing-key" not in summary_text
    assert cfg.public_summary()["gcp"]["auth_mode"] == "ADC_KEYLESS"


def test_env_example_contains_required_non_secret_placeholders() -> None:
    env_example = Path(__file__).resolve().parents[2] / ".env.example"
    assert env_example.exists()
    content = env_example.read_text(encoding="utf-8")
    for expected in (
        "DATA_BACKEND=gcp",
        "GEMINI_PROVIDER=vertexai",
        "GOOGLE_CLOUD_PROJECT=khaatavoice-prod",
        "GOOGLE_CLOUD_LOCATION=us-central1",
        "FIRESTORE_DATABASE=(default)",
        "BIGQUERY_DATASET=khaatavoice_audit",
        "BIGQUERY_LOCATION=asia-south1",
        "ODOO_URL=",
    ):
        assert expected in content
    # Ensure no real credentials leaked into .env.example
    assert "8.234.89.4" not in content
    assert "godwinjudah" not in content


def test_invalid_log_level_raises_validation_error() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, log_level="VERBOSE_INVALID")


# ---------------------------------------------------------------------------
# 2. Structured Log Redaction
# ---------------------------------------------------------------------------
def test_log_redaction_scrubs_sensitive_fields_and_tokens() -> None:
    payload = {
        "user": "rep1",
        "password": "my-secret-password",
        "nested": {"authorization": "Bearer abc.def.ghi", "api_key": "AIza123"},
        "amount": 10000,
    }
    scrubbed = redact_payload(payload)
    assert scrubbed["user"] == "rep1"
    assert scrubbed["amount"] == 10000
    assert scrubbed["password"] == REDACTED
    assert scrubbed["nested"]["authorization"] == REDACTED
    assert scrubbed["nested"]["api_key"] == REDACTED

    msg = redact_message("Login failed with Bearer tok_98765 and password=topsecret")
    assert "tok_98765" not in msg
    assert "topsecret" not in msg
    assert REDACTED in msg


# ---------------------------------------------------------------------------
# 3. Canonical Entity Models & Enum Validation
# ---------------------------------------------------------------------------
def test_canonical_enums_match_master_prompt() -> None:
    assert len(list(UserRole)) == 5
    assert len(list(SessionState)) == 11
    assert SessionState.AWAITING_CONFIRMATION == "AWAITING_CONFIRMATION"
    assert SessionState.NEEDS_CLARIFICATION == "NEEDS_CLARIFICATION"


def test_transaction_validation_rules() -> None:
    txn = Transaction(
        retailer_id="ret_sharma",
        representative_id="usr_rep1",
        transaction_type=TransactionType.COMBINED_PAYMENT_AND_RETURN,
        cash_received=Decimal("10000.00"),
        return_amount=Decimal("2000.00"),
        return_type=ReturnType.DAMAGED_GOODS,
        currency="inr",
    )
    assert txn.currency == "INR"
    assert txn.total_accounted_value == Decimal("12000.00")
    assert txn.transaction_version == 1

    # Both zero must fail
    with pytest.raises(ValidationError):
        Transaction(
            retailer_id="ret_sharma",
            representative_id="usr_rep1",
            transaction_type=TransactionType.CASH_PAYMENT,
            cash_received=Decimal("0"),
            return_amount=Decimal("0"),
        )

    # Return amount without return_type must fail
    with pytest.raises(ValidationError):
        Transaction(
            retailer_id="ret_sharma",
            representative_id="usr_rep1",
            transaction_type=TransactionType.PRODUCT_RETURN,
            cash_received=Decimal("0"),
            return_amount=Decimal("500"),
            return_type=ReturnType.NONE,
        )

    # Negative cash must fail
    with pytest.raises(ValidationError):
        Transaction(
            retailer_id="ret_sharma",
            representative_id="usr_rep1",
            transaction_type=TransactionType.CASH_PAYMENT,
            cash_received=Decimal("-100"),
        )


# ---------------------------------------------------------------------------
# 4. Offline SQLite Repository Full CRUD, Idempotency & Durability
# ---------------------------------------------------------------------------
def test_sqlite_persistence_all_9_entities_and_durability(tmp_path: Path) -> None:
    db_file = tmp_path / "f01_test.db"
    cfg = Settings(_env_file=None, data_backend="sqlite", sqlite_db_path=str(db_file))
    bundle = create_persistence_bundle(cfg)
    assert bundle.mode == "SQLITE_TEST"
    bundle.initialize()

    try:
        op = bundle.operational
        an = bundle.analytics

        # 1. User
        user = User(
            name="Ravi Kumar",
            email="Ravi@Distributor.in",
            auth_identifier="auth_ravi",
            role=UserRole.FIELD_REPRESENTATIVE,
            assigned_distributor="dist_01",
            assigned_retailer_ids=["ret_01"],
        )
        op.create_user(user)
        assert op.get_user_by_email("ravi@distributor.in") is not None
        with pytest.raises(DuplicateEntityError):
            op.create_user(user.model_copy(update={"id": "usr_duplicate"}))

        # 2. Retailer
        retailer = Retailer(
            id="ret_01",
            external_erp_id="odoo_partner_42",
            name="Sharma Traders",
            distributor_id="dist_01",
            credit_limit=Decimal("50000.00"),
            account_status=AccountStatus.ACTIVE,
        )
        op.upsert_retailer(retailer)
        assert op.get_retailer_by_external_id("odoo_partner_42").name == "Sharma Traders"

        # 3. Transaction + Idempotency Enforcement
        txn = Transaction(
            retailer_id="ret_01",
            representative_id=user.id,
            transaction_type=TransactionType.COMBINED_PAYMENT_AND_RETURN,
            cash_received=Decimal("10000.00"),
            return_amount=Decimal("2000.00"),
            return_type=ReturnType.DAMAGED_GOODS,
            idempotency_key="idem_fixed_001",
        )
        op.create_transaction(txn)
        assert op.get_transaction_by_idempotency_key("idem_fixed_001").id == txn.id
        with pytest.raises(DuplicateIdempotencyKeyError):
            op.create_transaction(txn.model_copy(update={"id": "txn_dup_002"}))

        # 4. Agent Session
        session = AgentSession(
            user_id=user.id,
            session_status=SessionState.AWAITING_CONFIRMATION,
            retailer_id="ret_01",
            current_transaction_id=txn.id,
        )
        op.create_session(session)
        assert op.get_session(session.id).session_status == SessionState.AWAITING_CONFIRMATION

        # 5. Transaction Confirmation
        conf = TransactionConfirmation(
            transaction_id=txn.id,
            transaction_version=1,
            confirmation_text="₹10,000 cash and ₹2,000 damaged return for Sharma Traders",
            confirmation_status=ConfirmationStatus.CONFIRMED,
            confirmed_by=user.id,
            confirmed_at=datetime.now(timezone.utc),
        )
        op.create_confirmation(conf)
        assert len(op.list_confirmations_for_transaction(txn.id)) == 1

        # 6. Policy Rule
        rule = PolicyRule(
            policy_name="Damaged Return Cap",
            policy_type=PolicyType.RETURN_CAP,
            configured_limit=Decimal("5000.00"),
            approval_requirement=ApprovalRequirement.MANAGER_APPROVAL,
        )
        op.create_policy_rule(rule)
        assert len(op.list_policy_rules(active_only=True)) == 1

        # 7. HITL Exception
        exc = HITLException(
            transaction_id=txn.id,
            policy_id=rule.id,
            retailer_id="ret_01",
            representative_id=user.id,
            assigned_manager_id="usr_mgr_1",
            exception_reason="Return exceeds cap",
            approval_status=ApprovalStatus.PENDING,
        )
        op.create_hitl_exception(exc)
        assert len(op.list_hitl_exceptions(assigned_manager_id="usr_mgr_1")) == 1

        # 8. Audit Event (with secret redaction check)
        audit = AuditEvent(
            actor_type=ActorType.AGENT,
            actor_id=user.id,
            session_id=session.id,
            transaction_id=txn.id,
            retailer_id="ret_01",
            event_type="TOOL_CALL",
            tool_name="get_retailer_ledger",
            request_metadata={"retailer_id": "ret_01", "password": "should-be-redacted"},
            response_metadata={"status": "ok"},
            result_status="SUCCESS",
        )
        an.append_audit_event(audit)
        fetched_audits = an.query_audit_events(transaction_id=txn.id)
        assert len(fetched_audits) == 1
        assert fetched_audits[0].request_metadata["password"] == REDACTED

        # 9. Transaction Usage Cost
        cost = TransactionUsageCost(
            transaction_id=txn.id,
            session_id=session.id,
            ai_model_identifier="gemini-live-2.5-flash",
            audio_input_seconds=18.5,
            audio_output_seconds=9.2,
            input_tokens=420,
            output_tokens=180,
            measured_ai_cost_usd=Decimal("0.004200"),
            estimated_ai_cost_usd=Decimal("0.004200"),
            infrastructure_cost_usd=Decimal("0.000800"),
            human_handling_cost_usd=Decimal("0.000000"),
            total_estimated_cost_usd=Decimal("0.005000"),
            pricing_source="Vertex AI Public Pricing 2026 + Configured Infra Estimate",
            measurement_type=MeasurementType.MIXED,
        )
        an.append_usage_cost(cost)
        fetched_costs = an.query_usage_costs(transaction_id=txn.id)
        assert len(fetched_costs) == 1
        assert fetched_costs[0].total_estimated_cost_usd == Decimal("0.005000")

        # Update missing entity raises EntityNotFoundError
        with pytest.raises(EntityNotFoundError):
            op.update_user(user.model_copy(update={"id": "usr_nonexistent"}))
    finally:
        bundle.close()

    # Reopen SQLite file to verify persistence across restarts
    bundle2 = create_persistence_bundle(cfg)
    try:
        assert bundle2.operational.get_transaction_by_idempotency_key("idem_fixed_001") is not None
        assert len(bundle2.analytics.query_audit_events(event_type="TOOL_CALL")) == 1
    finally:
        bundle2.close()


# ---------------------------------------------------------------------------
# 5. Cloud Firestore Adapter Keyless ADC & Idempotency Unit Tests
# ---------------------------------------------------------------------------
def test_firestore_repo_initializes_keyless_adc() -> None:
    with patch("app.persistence.firestore_repo.firestore.Client") as mock_client_cls:
        repo = FirestoreOperationalRepository(project="khaatavoice-prod", database="(default)")
        mock_client_cls.assert_called_once_with(project="khaatavoice-prod", database="(default)")
        health = repo.health_check()
        assert health["engine"] == "google-cloud-firestore"
        assert health["auth_mode"] == "ADC_KEYLESS"
        assert health["project"] == "khaatavoice-prod"
        assert health["database"] == "(default)"


def test_firestore_repo_enforces_transactional_idempotency() -> None:
    mock_client = MagicMock()
    idem_ref = MagicMock()
    txn_ref = MagicMock()

    def collection_side_effect(name: str):
        col = MagicMock()
        if name == "idempotency_keys":
            col.document.return_value = idem_ref
        elif name == "transactions":
            col.document.return_value = txn_ref
        return col

    mock_client.collection.side_effect = collection_side_effect
    repo = FirestoreOperationalRepository(
        project="khaatavoice-prod", database="(default)", client=mock_client
    )

    txn = Transaction(
        retailer_id="ret_01",
        representative_id="usr_01",
        transaction_type=TransactionType.CASH_PAYMENT,
        cash_received=Decimal("5000"),
        idempotency_key="idem_fs_dup",
    )

    # Simulate existing idempotency key snapshot inside Firestore transaction
    existing_snap = MagicMock(exists=True)
    idem_ref.get.return_value = existing_snap
    with patch(
        "app.persistence.firestore_repo.firestore.transactional",
        side_effect=lambda fn: fn,
    ):
        with pytest.raises(DuplicateIdempotencyKeyError):
            repo.create_transaction(txn)


# ---------------------------------------------------------------------------
# 6. BigQuery Adapter Keyless ADC & Auto-Table-Creation Unit Tests
# ---------------------------------------------------------------------------
def test_bigquery_repo_initializes_keyless_adc_and_auto_creates_tables() -> None:
    mock_bq = MagicMock()
    mock_bq.get_table.side_effect = NotFound("table does not exist")

    with patch("app.persistence.bigquery_repo.bigquery.Client", return_value=mock_bq) as mock_cls:
        repo = BigQueryAnalyticsRepository(
            project="khaatavoice-prod",
            dataset="khaatavoice_audit",
            location="asia-south1",
        )
        mock_cls.assert_called_once_with(project="khaatavoice-prod")

        repo.initialize()
        mock_bq.get_dataset.assert_called_once_with("khaatavoice-prod.khaatavoice_audit")
        assert mock_bq.create_table.call_count == 2
        created_tables = [
            f"{call.args[0].project}.{call.args[0].dataset_id}.{call.args[0].table_id}"
            for call in mock_bq.create_table.call_args_list
        ]
        assert "khaatavoice-prod.khaatavoice_audit.audit_events" in created_tables
        assert "khaatavoice-prod.khaatavoice_audit.transaction_usage_costs" in created_tables


def test_bigquery_repo_audit_insert_redacts_and_raises_on_errors() -> None:
    mock_bq = MagicMock()
    mock_bq.insert_rows_json.return_value = []
    repo = BigQueryAnalyticsRepository(
        project="khaatavoice-prod", dataset="khaatavoice_audit", client=mock_bq
    )

    event = AuditEvent(
        actor_type=ActorType.USER,
        actor_id="usr_1",
        event_type="LOGIN",
        request_metadata={"email": "a@b.com", "password": "plain-password"},
        result_status="SUCCESS",
    )
    repo.append_audit_event(event)
    inserted_row = mock_bq.insert_rows_json.call_args.args[1][0]
    assert "plain-password" not in inserted_row["request_metadata"]
    assert REDACTED in inserted_row["request_metadata"]

    # Simulate BigQuery streaming insert error
    mock_bq.insert_rows_json.return_value = [{"index": 0, "errors": ["invalid"]}]
    with pytest.raises(PersistenceError):
        repo.append_audit_event(event)


# ---------------------------------------------------------------------------
# 7. FastAPI Endpoints & OpenAPI Integration Tests
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_fastapi_health_status_and_openapi(tmp_path: Path) -> None:
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(tmp_path / "api_test.db"),
        odoo_password="secret-odoo-value",
        jwt_secret_key="secret-jwt-value",
    )
    app = create_app(settings=cfg)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r_health = await client.get("/health")
            assert r_health.status_code == 200
            assert r_health.headers.get("X-Request-ID", "").startswith("req_")
            assert r_health.json()["persistence_mode"] == "SQLITE_TEST"

            r_status = await client.get("/api/v1/system/status")
            assert r_status.status_code == 200
            body = r_status.json()
            assert body["status"] == "healthy"
            assert body["persistence"]["persistence_mode"] == "SQLITE_TEST"
            assert "secret-odoo-value" not in r_status.text
            assert "secret-jwt-value" not in r_status.text

            r_openapi = await client.get("/openapi.json")
            assert r_openapi.status_code == 200
            assert "/api/v1/system/status" in r_openapi.json()["paths"]


@pytest.mark.asyncio
async def test_fastapi_status_reports_gcp_live_mode_when_configured() -> None:
    cfg = Settings(_env_file=None, data_backend="gcp")
    mock_op = MagicMock()
    mock_op.health_check.return_value = {
        "status": "healthy",
        "engine": "google-cloud-firestore",
        "project": "khaatavoice-prod",
        "database": "(default)",
        "auth_mode": "ADC_KEYLESS",
    }
    mock_an = MagicMock()
    mock_an.health_check.return_value = {
        "status": "healthy",
        "engine": "google-cloud-bigquery",
        "project": "khaatavoice-prod",
        "dataset": "khaatavoice_audit",
        "location": "asia-south1",
        "auth_mode": "ADC_KEYLESS",
    }
    bundle = PersistenceBundle(mode="GCP_LIVE", operational=mock_op, analytics=mock_an)

    app = create_app(settings=cfg, persistence_override=bundle)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r_status = await client.get("/api/v1/system/status")
            assert r_status.status_code == 200
            body = r_status.json()
            assert body["status"] == "healthy"
            assert body["config"]["persistence_mode"] == "GCP_LIVE"
            assert body["persistence"]["operational"]["engine"] == "google-cloud-firestore"
            assert body["persistence"]["analytics"]["engine"] == "google-cloud-bigquery"


def test_firestore_list_transactions_skips_unrecognized_cross_branch_docs() -> None:
    mock_client = MagicMock()
    repo = FirestoreOperationalRepository(
        project="khaatavoice-prod", database="(default)", client=mock_client
    )

    valid_txn = Transaction(
        retailer_id="KV-RET-001",
        representative_id="usr_rep_1",
        transaction_type=TransactionType.CASH_PAYMENT,
        cash_received=Decimal("1000.00"),
    ).model_dump(mode="json")

    valid_doc = MagicMock(id=valid_txn["id"])
    valid_doc.to_dict.return_value = valid_txn

    invalid_doc = MagicMock(id="txn_cross_branch_sales_order")
    invalid_doc.to_dict.return_value = {
        "id": "txn_cross_branch_sales_order",
        "retailer_id": "KV-RET-001",
        "representative_id": "usr_rep_1",
        "transaction_type": "SALES_ORDER",
        "cash_received": "0",
        "return_amount": "0",
    }

    query_ref = MagicMock()
    query_ref.limit.return_value.stream.return_value = [invalid_doc, valid_doc]
    mock_client.collection.return_value = query_ref

    items = repo.list_transactions(limit=100)
    assert len(items) == 1
    assert items[0].id == valid_txn["id"]

    # Direct lookup on incompatible doc returns None instead of crashing 500
    bad_snap = MagicMock(exists=True, id="txn_cross_branch_sales_order")
    bad_snap.to_dict.return_value = invalid_doc.to_dict.return_value
    mock_client.collection.return_value.document.return_value.get.return_value = bad_snap
    assert repo.get_transaction("txn_cross_branch_sales_order") is None
