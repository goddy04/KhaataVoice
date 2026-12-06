"""BigQuery compliance audit & unit economics repository (Keyless ADC, asia-south1).

Connects using `bigquery.Client(project=...)` with zero hardcoded JSON key paths.
Writes to existing dataset `khaatavoice_audit` (location: `asia-south1`) and
auto-creates `audit_events` and `transaction_usage_costs` tables if absent.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from decimal import Decimal
from typing import Any

from google.api_core.exceptions import NotFound
from google.cloud import bigquery

from app.core.exceptions import PersistenceError
from app.core.logging import redact_payload
from app.models.entities import AuditEvent, TransactionUsageCost
from app.persistence.interfaces import AnalyticsRepository

logger = logging.getLogger(__name__)


AUDIT_EVENTS_SCHEMA = [
    bigquery.SchemaField("id", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("actor_type", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("actor_id", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("session_id", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("transaction_id", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("retailer_id", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("event_type", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("tool_name", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("request_metadata", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("response_metadata", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("result_status", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("previous_hash", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("event_hash", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("timestamp", "TIMESTAMP", mode="REQUIRED"),
]

TRANSACTION_USAGE_COSTS_SCHEMA = [
    bigquery.SchemaField("id", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("transaction_id", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("session_id", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("ai_model_identifier", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("audio_input_seconds", "FLOAT64", mode="REQUIRED"),
    bigquery.SchemaField("audio_output_seconds", "FLOAT64", mode="REQUIRED"),
    bigquery.SchemaField("input_tokens", "INT64", mode="REQUIRED"),
    bigquery.SchemaField("output_tokens", "INT64", mode="REQUIRED"),
    bigquery.SchemaField("retry_count", "INT64", mode="REQUIRED"),
    bigquery.SchemaField("measured_ai_cost_usd", "NUMERIC", mode="REQUIRED"),
    bigquery.SchemaField("estimated_ai_cost_usd", "NUMERIC", mode="REQUIRED"),
    bigquery.SchemaField("infrastructure_cost_usd", "NUMERIC", mode="REQUIRED"),
    bigquery.SchemaField("human_handling_cost_usd", "NUMERIC", mode="REQUIRED"),
    bigquery.SchemaField("total_estimated_cost_usd", "NUMERIC", mode="REQUIRED"),
    bigquery.SchemaField("currency", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("pricing_source", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("measurement_type", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("created_at", "TIMESTAMP", mode="REQUIRED"),
]


class BigQueryAnalyticsRepository(AnalyticsRepository):
    """Production BigQuery repository targeting `khaatavoice_audit` in `asia-south1`."""

    AUDIT_TABLE = "audit_events"
    USAGE_COST_TABLE = "transaction_usage_costs"

    def __init__(
        self,
        *,
        project: str,
        dataset: str = "khaatavoice_audit",
        location: str = "asia-south1",
        client: Any | None = None,
    ) -> None:
        self._project = project
        self._dataset = dataset
        self._location = location
        # Keyless ADC initialization — no JSON key file paths
        self._client = client if client is not None else bigquery.Client(project=project)

    def _table_id(self, table_name: str) -> str:
        return f"{self._project}.{self._dataset}.{table_name}"

    def _ensure_table(
        self,
        table_name: str,
        schema: list[bigquery.SchemaField],
        partition_field: str,
    ) -> None:
        table_id = self._table_id(table_name)
        try:
            self._client.get_table(table_id)
        except NotFound:
            table = bigquery.Table(table_id, schema=schema)
            table.time_partitioning = bigquery.TimePartitioning(
                type_=bigquery.TimePartitioningType.DAY,
                field=partition_field,
            )
            self._client.create_table(table, exists_ok=True)
            logger.info(
                "Auto-created BigQuery table",
                extra={"context": {"table_id": table_id, "location": self._location}},
            )

    def initialize(self) -> None:
        """Verify dataset accessibility and auto-create missing compliance/economics tables."""
        try:
            dataset_ref = f"{self._project}.{self._dataset}"
            self._client.get_dataset(dataset_ref)
            self._ensure_table(self.AUDIT_TABLE, AUDIT_EVENTS_SCHEMA, "timestamp")
            self._ensure_table(
                self.USAGE_COST_TABLE, TRANSACTION_USAGE_COSTS_SCHEMA, "created_at"
            )
        except Exception as exc:
            raise PersistenceError(
                f"Failed to initialize BigQuery dataset '{self._dataset}': {exc}"
            ) from exc

    def health_check(self) -> dict[str, Any]:
        try:
            dataset_ref = f"{self._project}.{self._dataset}"
            self._client.get_dataset(dataset_ref)
            return {
                "status": "healthy",
                "engine": "google-cloud-bigquery",
                "project": self._project,
                "dataset": self._dataset,
                "location": self._location,
                "auth_mode": "ADC_KEYLESS",
            }
        except Exception as exc:
            logger.warning("BigQuery health check failed: %s", exc)
            return {
                "status": "degraded",
                "engine": "google-cloud-bigquery",
                "project": self._project,
                "dataset": self._dataset,
                "location": self._location,
                "auth_mode": "ADC_KEYLESS",
                "error": str(exc),
            }

    def close(self) -> None:
        close_fn = getattr(self._client, "close", None)
        if callable(close_fn):
            close_fn()

    def append_audit_event(self, event: AuditEvent) -> AuditEvent:
        row = {
            "id": event.id,
            "actor_type": event.actor_type.value,
            "actor_id": event.actor_id,
            "session_id": event.session_id,
            "transaction_id": event.transaction_id,
            "retailer_id": event.retailer_id,
            "event_type": event.event_type,
            "tool_name": event.tool_name,
            "request_metadata": json.dumps(redact_payload(event.request_metadata), default=str),
            "response_metadata": json.dumps(redact_payload(event.response_metadata), default=str),
            "result_status": event.result_status,
            "previous_hash": event.previous_hash,
            "event_hash": event.event_hash,
            "timestamp": event.timestamp.isoformat(),
        }
        errors = self._client.insert_rows_json(self._table_id(self.AUDIT_TABLE), [row])
        if errors:
            raise PersistenceError(f"BigQuery audit insert failed: {errors}")
        return event

    def query_audit_events(
        self,
        *,
        actor_id: str | None = None,
        retailer_id: str | None = None,
        transaction_id: str | None = None,
        event_type: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 100,
    ) -> list[AuditEvent]:
        clauses: list[str] = ["1 = 1"]
        params: list[bigquery.ScalarQueryParameter] = []

        if actor_id:
            clauses.append("actor_id = @actor_id")
            params.append(bigquery.ScalarQueryParameter("actor_id", "STRING", actor_id))
        if retailer_id:
            clauses.append("retailer_id = @retailer_id")
            params.append(bigquery.ScalarQueryParameter("retailer_id", "STRING", retailer_id))
        if transaction_id:
            clauses.append("transaction_id = @transaction_id")
            params.append(bigquery.ScalarQueryParameter("transaction_id", "STRING", transaction_id))
        if event_type:
            clauses.append("event_type = @event_type")
            params.append(bigquery.ScalarQueryParameter("event_type", "STRING", event_type))
        if start_time:
            clauses.append("timestamp >= @start_time")
            params.append(bigquery.ScalarQueryParameter("start_time", "TIMESTAMP", start_time))
        if end_time:
            clauses.append("timestamp <= @end_time")
            params.append(bigquery.ScalarQueryParameter("end_time", "TIMESTAMP", end_time))

        params.append(bigquery.ScalarQueryParameter("limit", "INT64", limit))
        sql = (
            f"SELECT * FROM `{self._table_id(self.AUDIT_TABLE)}` "
            f"WHERE {' AND '.join(clauses)} "
            f"ORDER BY timestamp DESC LIMIT @limit"
        )
        job_config = bigquery.QueryJobConfig(query_parameters=params)
        rows = self._client.query(sql, job_config=job_config, location=self._location).result()
        results: list[AuditEvent] = []
        for row in rows:
            try:
                data = dict(row)
                data["request_metadata"] = json.loads(data.get("request_metadata") or "{}")
                data["response_metadata"] = json.loads(data.get("response_metadata") or "{}")
                results.append(AuditEvent.model_validate(data))
            except Exception as exc:
                logger.warning("Skipping unreadable BigQuery audit_events row: %s", exc)
        return results

    def append_usage_cost(self, record: TransactionUsageCost) -> TransactionUsageCost:
        row = {
            "id": record.id,
            "transaction_id": record.transaction_id,
            "session_id": record.session_id,
            "ai_model_identifier": record.ai_model_identifier,
            "audio_input_seconds": record.audio_input_seconds,
            "audio_output_seconds": record.audio_output_seconds,
            "input_tokens": record.input_tokens,
            "output_tokens": record.output_tokens,
            "retry_count": record.retry_count,
            "measured_ai_cost_usd": str(record.measured_ai_cost_usd),
            "estimated_ai_cost_usd": str(record.estimated_ai_cost_usd),
            "infrastructure_cost_usd": str(record.infrastructure_cost_usd),
            "human_handling_cost_usd": str(record.human_handling_cost_usd),
            "total_estimated_cost_usd": str(record.total_estimated_cost_usd),
            "currency": record.currency,
            "pricing_source": record.pricing_source,
            "measurement_type": record.measurement_type.value,
            "created_at": record.created_at.isoformat(),
        }
        errors = self._client.insert_rows_json(self._table_id(self.USAGE_COST_TABLE), [row])
        if errors:
            raise PersistenceError(f"BigQuery usage cost insert failed: {errors}")
        return record

    def query_usage_costs(
        self,
        *,
        transaction_id: str | None = None,
        session_id: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 200,
    ) -> list[TransactionUsageCost]:
        clauses: list[str] = ["1 = 1"]
        params: list[bigquery.ScalarQueryParameter] = []

        if transaction_id:
            clauses.append("transaction_id = @transaction_id")
            params.append(bigquery.ScalarQueryParameter("transaction_id", "STRING", transaction_id))
        if session_id:
            clauses.append("session_id = @session_id")
            params.append(bigquery.ScalarQueryParameter("session_id", "STRING", session_id))
        if start_time:
            clauses.append("created_at >= @start_time")
            params.append(bigquery.ScalarQueryParameter("start_time", "TIMESTAMP", start_time))
        if end_time:
            clauses.append("created_at <= @end_time")
            params.append(bigquery.ScalarQueryParameter("end_time", "TIMESTAMP", end_time))

        params.append(bigquery.ScalarQueryParameter("limit", "INT64", limit))
        sql = (
            f"SELECT * FROM `{self._table_id(self.USAGE_COST_TABLE)}` "
            f"WHERE {' AND '.join(clauses)} "
            f"ORDER BY created_at DESC LIMIT @limit"
        )
        job_config = bigquery.QueryJobConfig(query_parameters=params)
        rows = self._client.query(sql, job_config=job_config, location=self._location).result()
        results: list[TransactionUsageCost] = []
        for row in rows:
            try:
                data = dict(row)
                for field in (
                    "measured_ai_cost_usd",
                    "estimated_ai_cost_usd",
                    "infrastructure_cost_usd",
                    "human_handling_cost_usd",
                    "total_estimated_cost_usd",
                ):
                    if data.get(field) is not None and not isinstance(data[field], Decimal):
                        data[field] = Decimal(str(data[field]))
                results.append(TransactionUsageCost.model_validate(data))
            except Exception as exc:
                logger.warning("Skipping unreadable BigQuery usage_costs row: %s", exc)
        return results
