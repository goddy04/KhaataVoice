"""Automated unit and integration tests for F10: BigQuery Unit Economics Engine & Usage Metering."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.agent.governance_gateway import GovernanceAgentGateway
from app.core.config import Settings
from app.main import create_app
from app.models.entities import CostAssumptions, PolicyRule, User
from app.models.enums import (
    ApprovalRequirement,
    MeasurementType,
    PolicyType,
    UserRole,
)
from app.persistence.factory import create_persistence_bundle
from app.security.passwords import hash_password
from app.services.hitl_service import HITLService
from app.services.unit_economics_service import UnitEconomicsService
from tests.test_f03_odoo_erp import _make_adapter


def _seed_users_and_app(tmp_path: Path, db_name: str = "f10.db") -> tuple[Any, dict[str, User], Any, Settings]:
    db_file = tmp_path / db_name
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f10-unit-economics-secret-key-at-least-32-bytes",
    )
    bundle = create_persistence_bundle(cfg)
    bundle.initialize()
    rep = bundle.operational.create_user(
        User(
            name="Ravi Field Rep",
            email="rep@dist.in",
            auth_identifier="local:rep@dist.in",
            password_hash=hash_password("Pass#2026"),
            role=UserRole.FIELD_REPRESENTATIVE,
            assigned_distributor="dist_01",
            assigned_retailer_ids=["KV-RET-001", "KV-RET-003"],
        )
    )
    manager = bundle.operational.create_user(
        User(
            name="Meera Sales Manager",
            email="manager@dist.in",
            auth_identifier="local:manager@dist.in",
            password_hash=hash_password("Pass#2026"),
            role=UserRole.SALES_MANAGER,
            assigned_distributor="dist_01",
        )
    )
    admin = bundle.operational.create_user(
        User(
            name="Arjun Admin",
            email="admin@dist.in",
            auth_identifier="local:admin@dist.in",
            password_hash=hash_password("Pass#2026"),
            role=UserRole.DISTRIBUTOR_ADMIN,
            assigned_distributor="dist_01",
        )
    )
    auditor = bundle.operational.create_user(
        User(
            name="Priya Auditor",
            email="auditor@dist.in",
            auth_identifier="local:auditor@dist.in",
            password_hash=hash_password("Pass#2026"),
            role=UserRole.AUDITOR,
            assigned_distributor="dist_01",
        )
    )
    bundle.close()

    adapter, fake_rpc = _make_adapter()
    app = create_app(settings=cfg, erp_override=adapter)
    return app, {"rep": rep, "manager": manager, "admin": admin, "auditor": auditor}, adapter, cfg


# ---------------------------------------------------------------------------
# 1. AI Token/Audio Cost Math (Zero Double-Counting) & Manual/HITL Formulas
# ---------------------------------------------------------------------------
def test_unit_economics_cost_math_avoids_double_counting() -> None:
    assumptions = CostAssumptions(distributor_id="dist_01")

    # Scenario matching live F09 benchmark: 4s audio in (~100 tok), 2600 total in tok;
    # 5s audio out (~125 tok), 225 total out tok.
    measured, estimated, has_measured = UnitEconomicsService.calculate_ai_cost(
        assumptions=assumptions,
        audio_input_seconds=4.0,
        audio_output_seconds=5.0,
        input_tokens=2600,
        output_tokens=225,
    )
    assert has_measured is True
    assert estimated == Decimal("0.000000")
    # Text in: 2500 * 0.50/1M = 0.001250; Audio in: 100 * 3.00/1M = 0.000300 -> 0.001550
    # Text out: 100 * 2.00/1M = 0.000200; Audio out: 125 * 12.00/1M = 0.001500 -> 0.001700
    assert measured == Decimal("0.003250")

    # Audio-only fallback when tokens missing -> ESTIMATED (not measured)
    m2, e2, has_m2 = UnitEconomicsService.calculate_ai_cost(
        assumptions=assumptions,
        audio_input_seconds=4.0,
        audio_output_seconds=4.0,
        input_tokens=0,
        output_tokens=0,
    )
    assert has_m2 is False
    assert m2 == Decimal("0.000000")
    assert e2 > Decimal("0")

    # Infra + retry surcharge
    infra_0 = UnitEconomicsService.calculate_infrastructure_cost(assumptions=assumptions, retry_count=0)
    infra_2 = UnitEconomicsService.calculate_infrastructure_cost(assumptions=assumptions, retry_count=2)
    assert infra_0 == Decimal("0.000700")
    assert infra_2 == Decimal("0.000910")  # 0.0007 * (1 + 2 * 0.15)

    # Human HITL review (2 min @ $6/hr = $0.20) & Manual baseline (4.5 min @ $3/hr = $0.225)
    hitl_cost = UnitEconomicsService.calculate_hitl_human_cost(
        assumptions=assumptions, include_hitl_review=True
    )
    manual_cost = UnitEconomicsService.calculate_manual_cost_per_txn(assumptions)
    assert hitl_cost == Decimal("0.200000")
    assert manual_cost == Decimal("0.225000")


# ---------------------------------------------------------------------------
# 2. Automatic Cost Metering on Voice Commit, HITL Decision, and ERP Failure
# ---------------------------------------------------------------------------
def test_automatic_metering_on_voice_commit_hitl_and_failure(tmp_path: Path) -> None:
    db_file = tmp_path / "f10_metering.db"
    cfg = Settings(_env_file=None, data_backend="sqlite", sqlite_db_path=str(db_file))
    persistence = create_persistence_bundle(cfg)
    persistence.initialize()
    try:
        rep = persistence.operational.create_user(
            User(
                name="Ravi",
                email="ravi@dist.in",
                auth_identifier="local:ravi",
                role=UserRole.FIELD_REPRESENTATIVE,
                assigned_distributor="dist_01",
                assigned_retailer_ids=["KV-RET-001", "KV-RET-003"],
            )
        )
        manager = persistence.operational.create_user(
            User(
                name="Meera",
                email="meera@dist.in",
                auth_identifier="local:meera",
                role=UserRole.SALES_MANAGER,
                assigned_distributor="dist_01",
            )
        )
        # Add return-cap policy requiring manager approval above ₹1,500
        persistence.operational.create_policy_rule(
            PolicyRule(
                policy_name="Damaged Return Cap",
                policy_type=PolicyType.RETURN_CAP,
                configured_limit=Decimal("1500.00"),
                approval_requirement=ApprovalRequirement.MANAGER_APPROVAL,
                active_status=True,
            )
        )

        adapter, _ = _make_adapter()
        gateway = GovernanceAgentGateway(persistence=persistence, erp=adapter, settings=cfg)

        # Voice Session 1: Straight-through cash commit with real measured Vertex AI telemetry
        s1 = gateway.session_service.create_session(user=rep, channel="voice_live_ws")
        gateway.session_service.transition_state(
            session=s1,
            new_state=s1.session_status,
            metadata_updates={
                "usage_telemetry": {
                    "model_identifier": "gemini-live-2.5-flash-native-audio",
                    "audio_input_seconds": 4.0,
                    "audio_output_seconds": 5.0,
                    "input_tokens": 2600,
                    "output_tokens": 225,
                    "retry_count": 0,
                    "interruption_count": 1,
                    "tool_call_count": 5,
                }
            },
        )
        assert gateway.execute_tool(
            session_id=s1.id, actor=rep, tool_name="get_retailer_ledger", arguments={"retailer_id": "KV-RET-001"}
        ).ok
        draft1 = gateway.execute_tool(
            session_id=s1.id,
            actor=rep,
            tool_name="draft_or_update_transaction",
            arguments={"retailer_id": "KV-RET-001", "cash_received": 5000, "return_amount": 0, "return_type": "none"},
        )
        assert draft1.ok
        txn1_id = draft1.data["transaction"]["id"]
        assert gateway.execute_tool(session_id=s1.id, actor=rep, tool_name="check_policy", arguments={}).ok
        conf1 = gateway.execute_tool(
            session_id=s1.id,
            actor=rep,
            tool_name="record_confirmation",
            arguments={"confirmation_text": "Kumar Stores ₹5,000 cash", "expected_version": 1},
        )
        assert conf1.ok
        commit1 = gateway.execute_tool(
            session_id=s1.id,
            actor=rep,
            tool_name="commit_txn",
            arguments={"confirmation_id": conf1.data["confirmation"]["id"]},
        )
        assert commit1.ok

        costs_t1 = persistence.analytics.query_usage_costs(transaction_id=txn1_id)
        assert len(costs_t1) == 1
        assert costs_t1[0].measurement_type == MeasurementType.MIXED
        assert costs_t1[0].input_tokens == 2600
        assert costs_t1[0].measured_ai_cost_usd == Decimal("0.003250")
        assert costs_t1[0].infrastructure_cost_usd == Decimal("0.000700")
        assert costs_t1[0].human_handling_cost_usd == Decimal("0.000000")
        assert costs_t1[0].total_estimated_cost_usd == Decimal("0.003950")

        # Voice Session 2: HITL escalation -> manager approval with auto_commit=True
        s2 = gateway.session_service.create_session(user=rep, channel="voice_live_ws")
        gateway.session_service.transition_state(
            session=s2,
            new_state=s2.session_status,
            metadata_updates={
                "usage_telemetry": {
                    "model_identifier": "gemini-live-2.5-flash-native-audio",
                    "audio_input_seconds": 6.0,
                    "audio_output_seconds": 6.0,
                    "input_tokens": 3000,
                    "output_tokens": 300,
                    "retry_count": 1,
                }
            },
        )
        draft2 = gateway.execute_tool(
            session_id=s2.id,
            actor=rep,
            tool_name="draft_or_update_transaction",
            arguments={
                "retailer_id": "KV-RET-001",
                "cash_received": 4000,
                "return_amount": 2000,
                "return_type": "damaged_goods",
            },
        )
        txn2_id = draft2.data["transaction"]["id"]
        pol2 = gateway.execute_tool(session_id=s2.id, actor=rep, tool_name="check_policy", arguments={})
        assert pol2.data["decision"] == "REQUIRES_APPROVAL"
        conf2 = gateway.execute_tool(
            session_id=s2.id,
            actor=rep,
            tool_name="record_confirmation",
            arguments={"confirmation_text": "Kumar Stores ₹4,000 cash + ₹2,000 damaged return", "expected_version": 1},
        )
        assert conf2.ok
        esc2 = gateway.execute_tool(
            session_id=s2.id, actor=rep, tool_name="escalate_hitl", arguments={"reason": "Damaged return > ₹1,500"}
        )
        assert esc2.ok

        hitl_svc = HITLService(persistence=persistence, erp=adapter, settings=cfg)
        hitl_svc.approve_exception(
            exception_id=esc2.data["id"],
            manager=manager,
            comment="Approved damaged carton credit",
            auto_commit=True,
        )

        # Txn 2 should have 2 append-only rows (1 HITL human review + 1 commit AI+infra),
        # rolled up cleanly into 1 metered transaction!
        costs_t2 = persistence.analytics.query_usage_costs(transaction_id=txn2_id)
        assert len(costs_t2) == 2

        ue = UnitEconomicsService(persistence=persistence, settings=cfg)
        report = ue.get_unit_economics(user=manager)
        assert report["data_basis"] == "OBSERVED_BIGQUERY_RECORDS"
        assert report["transactions_metered"] == 2
        assert Decimal(report["observed_totals"]["total_measured_ai_cost_usd"]) > Decimal("0")
        assert Decimal(report["observed_totals"]["total_human_handling_cost_usd"]) == Decimal("0.200000")
        assert len(report["volume_projections"]) == 4
    finally:
        persistence.close()


# ---------------------------------------------------------------------------
# 3. Analytics & Admin Cost Assumptions REST APIs + Strict RBAC + Empty State
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_analytics_and_admin_cost_assumptions_apis_and_rbac(tmp_path: Path) -> None:
    app, _users, _adapter, _cfg = _seed_users_and_app(tmp_path)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:

            async def _login(email: str) -> dict[str, str]:
                r = await client.post("/api/v1/auth/login", json={"email": email, "password": "Pass#2026"})
                assert r.status_code == 200
                return {"Authorization": f"Bearer {r.json()['access_token']}"}

            rep_h = await _login("rep@dist.in")
            mgr_h = await _login("manager@dist.in")
            adm_h = await _login("admin@dist.in")
            aud_h = await _login("auditor@dist.in")

            # 1. RBAC: Field Rep blocked (403) from analytics & admin cost assumptions
            for path in (
                "/api/v1/analytics/overview",
                "/api/v1/analytics/transactions",
                "/api/v1/analytics/agent-usage",
                "/api/v1/analytics/unit-economics",
                "/api/v1/admin/cost-assumptions",
            ):
                r_rep = await client.get(path, headers=rep_h)
                assert r_rep.status_code == 403, f"Rep should be blocked on {path}"

            # Manager blocked from admin cost-assumptions mutation, allowed on analytics
            assert (await client.get("/api/v1/admin/cost-assumptions", headers=mgr_h)).status_code == 403
            assert (await client.get("/api/v1/analytics/overview", headers=mgr_h)).status_code == 200
            assert (await client.get("/api/v1/analytics/unit-economics", headers=aud_h)).status_code == 200

            # 2. Honest empty-state check before any metered transactions
            r_empty = await client.get("/api/v1/analytics/unit-economics", headers=adm_h)
            assert r_empty.status_code == 200
            empty_body = r_empty.json()
            assert empty_body["transactions_metered"] == 0
            assert empty_body["data_basis"] == "MODEL_ASSUMPTIONS_ONLY"

            # 3. Admin updates cost assumptions -> persisted & audited
            r_get = await client.get("/api/v1/admin/cost-assumptions", headers=adm_h)
            assert r_get.status_code == 200
            assert Decimal(r_get.json()["manual_processing_minutes_per_txn"]) == Decimal("4.50")

            r_patch = await client.patch(
                "/api/v1/admin/cost-assumptions",
                headers=adm_h,
                json={
                    "manual_processing_minutes_per_txn": "6.00",
                    "manual_staff_hourly_wage_usd": "4.00",
                    "monthly_fixed_operating_cost_usd": "60.00",
                },
            )
            assert r_patch.status_code == 200
            assert Decimal(r_patch.json()["manual_processing_minutes_per_txn"]) == Decimal("6.00")

            # Verify audit event written
            r_aud = await client.get(
                "/api/v1/audit/events?event_type=ADMIN_COST_ASSUMPTIONS_UPDATED", headers=aud_h
            )
            assert r_aud.status_code == 200
            assert r_aud.json()["count"] >= 1

            # 4. Commit a real transaction via REST -> automatically metered & reflected in all 4 analytics APIs
            r_draft = await client.post(
                "/api/v1/transactions/draft",
                headers=rep_h,
                json={"retailer_id": "KV-RET-001", "cash_received": "5000.00", "return_amount": "0.00"},
            )
            assert r_draft.status_code == 201
            txn_id = r_draft.json()["id"]

            assert (await client.post(f"/api/v1/transactions/{txn_id}/validate", headers=rep_h)).status_code == 200
            r_conf = await client.post(
                f"/api/v1/transactions/{txn_id}/confirm",
                headers=rep_h,
                json={"confirmation_text": "Kumar Stores ₹5000 cash", "expected_version": 1},
            )
            assert r_conf.status_code == 200
            conf_id = r_conf.json()["confirmation"]["id"]

            r_commit = await client.post(
                f"/api/v1/transactions/{txn_id}/commit",
                headers=rep_h,
                json={"confirmation_id": conf_id},
            )
            assert r_commit.status_code == 200

            # Now check all 4 analytics endpoints
            ov = (await client.get("/api/v1/analytics/overview", headers=adm_h)).json()
            assert ov["completed_transactions"] == 1
            assert ov["transactions_metered"] == 1
            assert ov["straight_through_rate_pct"] == 100.0

            tx_rep = (await client.get("/api/v1/analytics/transactions", headers=adm_h)).json()
            assert tx_rep["metered_count"] == 1
            assert tx_rep["transactions"][0]["transaction_id"] == txn_id
            assert Decimal(tx_rep["transactions"][0]["manual_baseline_cost_usd"]) == Decimal("0.400000")

            ag_rep = (await client.get("/api/v1/analytics/agent-usage", headers=adm_h)).json()
            assert ag_rep["measurement_type"] == "MEASURED"
            assert ag_rep["metered_ai_transactions"] == 1

            ue_rep = (await client.get("/api/v1/analytics/unit-economics?volumes=200,1000", headers=adm_h)).json()
            assert ue_rep["data_basis"] == "OBSERVED_BIGQUERY_RECORDS"
            assert ue_rep["transactions_metered"] == 1
            assert Decimal(ue_rep["per_transaction_economics"]["manual_cost_per_txn_usd"]) == Decimal("0.400000")
            assert len(ue_rep["volume_projections"]) == 2
            assert ue_rep["volume_projections"][0]["daily_transactions"] == 200
            assert Decimal(ue_rep["volume_projections"][1]["monthly_net_benefit_usd"]) > Decimal("0")

            # 5. Reset cost assumptions back to published Vertex AI defaults
            r_reset = await client.post("/api/v1/admin/cost-assumptions/reset", headers=adm_h)
            assert r_reset.status_code == 200
            assert Decimal(r_reset.json()["ai_audio_input_rate_per_1m_usd"]) == Decimal("3.00")
            assert Decimal(r_reset.json()["manual_processing_minutes_per_txn"]) == Decimal("4.50")

            # 6. Automatic cloud-telemetry endpoint (RBAC + structure)
            assert (await client.get("/api/v1/analytics/cloud-telemetry", headers=rep_h)).status_code == 403
            r_ct = await client.get("/api/v1/analytics/cloud-telemetry", headers=adm_h)
            assert r_ct.status_code == 200
            ct_body = r_ct.json()
            assert ct_body["pricing_mode"] in {"OFFLINE_TEST_FALLBACK", "LIVE_GCP_BILLING_CATALOG"}
            assert "live_pricing_catalog" in ct_body
            assert "vertex_ai_live" in ct_body
            assert "bigquery_live" in ct_body
