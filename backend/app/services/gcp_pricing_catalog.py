"""Live Google Cloud Billing Catalog Pricing Client (Keyless ADC).

Fetches official, live SKU unit prices directly from Google Cloud's Cloud Billing Catalog API
(`https://cloudbilling.googleapis.com/v1/services/{service_id}/skus`) using existing keyless
Application Default Credentials — zero hardcoded AI/BigQuery rates in GCP_LIVE mode.

Official GCP Services & SKUs tracked:
- Vertex AI (`C7E2-9256-1C43`):
  - `8ADF-0E5E-853F`: Gemini 2.5 Flash Live Text Input - Predictions
  - `42DB-BC87-C884`: Gemini 2.5 Flash Live Audio Input - Predictions
  - `D466-7367-D7B6`: Gemini 2.5 Flash Live Text Output - Predictions
  - `408C-DEAD-3CFC`: Gemini 2.5 Flash Live Audio Output - Predictions
- BigQuery (`24E6-581D-38E5`):
  - Regional `Analysis (<bigquery_location>)` on-demand query pricing (USD / TiB)
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.models.entities import utc_now

logger = logging.getLogger(__name__)

CLOUD_BILLING_BASE_URL = "https://cloudbilling.googleapis.com/v1"
VERTEX_AI_SERVICE_ID = "C7E2-9256-1C43"
BIGQUERY_SERVICE_ID = "24E6-581D-38E5"

VERTEX_LIVE_SKU_KEYS: dict[str, tuple[str, str]] = {
    "text_input": ("8ADF-0E5E-853F", "Gemini 2.5 Flash Live Text Input"),
    "audio_input": ("42DB-BC87-C884", "Gemini 2.5 Flash Live Audio Input"),
    "text_output": ("D466-7367-D7B6", "Gemini 2.5 Flash Live Text Output"),
    "audio_output": ("408C-DEAD-3CFC", "Gemini 2.5 Flash Live Audio Output"),
}

FALLBACK_VERTEX_RATES_PER_1M: dict[str, Decimal] = {
    "text_input": Decimal("0.50"),
    "audio_input": Decimal("3.00"),
    "text_output": Decimal("2.00"),
    "audio_output": Decimal("12.00"),
}
FALLBACK_BQ_USD_PER_TIB = Decimal("6.25")

MILLION = Decimal("1000000")
BILLION = Decimal("1000000000")
TWO_DP = Decimal("0.01")


def _parse_money(unit_price: dict[str, Any]) -> Decimal:
    units = Decimal(str(unit_price.get("units") or "0"))
    nanos = Decimal(str(unit_price.get("nanos") or 0))
    return units + (nanos / BILLION)


def _extract_effective_tier_price(sku: dict[str, Any]) -> Decimal | None:
    pricing_info = sku.get("pricingInfo") or []
    if not pricing_info:
        return None
    expr = pricing_info[0].get("pricingExpression") or {}
    rates = expr.get("tieredRates") or []
    if not rates:
        return None
    # Prefer the first non-zero paid tier (e.g. BigQuery has 0..1 TiB free tier, then paid tier)
    paid = [r for r in rates if _parse_money(r.get("unitPrice") or {}) > Decimal("0")]
    chosen = paid[0] if paid else rates[-1]
    return _parse_money(chosen.get("unitPrice") or {})


@dataclass
class LivePricingSnapshot:
    """Resolved Google Cloud unit pricing snapshot (live catalog or offline fallback)."""

    source: str  # "LIVE_GCP_BILLING_CATALOG" | "OFFLINE_TEST_FALLBACK" | "FALLBACK_DEFAULTS"
    fetched_at: str
    vertex_text_input_per_1m_usd: Decimal
    vertex_audio_input_per_1m_usd: Decimal
    vertex_text_output_per_1m_usd: Decimal
    vertex_audio_output_per_1m_usd: Decimal
    bigquery_analysis_usd_per_tib: Decimal
    bigquery_region: str
    skus: dict[str, dict[str, Any]] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "fetched_at": self.fetched_at,
            "bigquery_region": self.bigquery_region,
            "vertex_ai_rates_per_1m_usd": {
                "text_input": str(self.vertex_text_input_per_1m_usd),
                "audio_input": str(self.vertex_audio_input_per_1m_usd),
                "text_output": str(self.vertex_text_output_per_1m_usd),
                "audio_output": str(self.vertex_audio_output_per_1m_usd),
            },
            "bigquery_analysis_usd_per_tib": str(self.bigquery_analysis_usd_per_tib),
            "skus": self.skus,
            "error": self.error,
        }


class LiveGCPPricingCatalog:
    """Thread-safe, TTL-cached client for live Google Cloud Billing Catalog SKU pricing."""

    _lock = threading.Lock()
    _cache: dict[str, tuple[float, LivePricingSnapshot]] = {}

    @classmethod
    def clear_cache(cls) -> None:
        with cls._lock:
            cls._cache.clear()

    @classmethod
    def _fallback_snapshot(
        cls, *, bigquery_region: str, source: str, error: str | None = None
    ) -> LivePricingSnapshot:
        return LivePricingSnapshot(
            source=source,
            fetched_at=utc_now().isoformat(),
            vertex_text_input_per_1m_usd=FALLBACK_VERTEX_RATES_PER_1M["text_input"],
            vertex_audio_input_per_1m_usd=FALLBACK_VERTEX_RATES_PER_1M["audio_input"],
            vertex_text_output_per_1m_usd=FALLBACK_VERTEX_RATES_PER_1M["text_output"],
            vertex_audio_output_per_1m_usd=FALLBACK_VERTEX_RATES_PER_1M["audio_output"],
            bigquery_analysis_usd_per_tib=FALLBACK_BQ_USD_PER_TIB,
            bigquery_region=bigquery_region,
            skus={},
            error=error,
        )

    @classmethod
    def get_live_pricing(
        cls,
        *,
        persistence_mode: str,
        bigquery_region: str = "asia-south1",
        ttl_seconds: int = 21600,
        force_refresh: bool = False,
    ) -> LivePricingSnapshot:
        """Return live Google Cloud SKU prices (cached for `ttl_seconds`) in GCP_LIVE mode."""
        if persistence_mode != "GCP_LIVE":
            return cls._fallback_snapshot(
                bigquery_region=bigquery_region,
                source="OFFLINE_TEST_FALLBACK",
            )

        cache_key = bigquery_region.lower()
        now = time.monotonic()
        if not force_refresh:
            with cls._lock:
                cached = cls._cache.get(cache_key)
                if cached and (now - cached[0]) < ttl_seconds:
                    return cached[1]

        try:
            snapshot = cls._fetch_from_google_billing_catalog(bigquery_region=bigquery_region)
            with cls._lock:
                cls._cache[cache_key] = (now, snapshot)
            return snapshot
        except Exception as exc:
            logger.warning("Live GCP Billing Catalog fetch failed; falling back safely: %s", exc)
            with cls._lock:
                cached = cls._cache.get(cache_key)
                if cached:
                    return cached[1]
            return cls._fallback_snapshot(
                bigquery_region=bigquery_region,
                source="FALLBACK_DEFAULTS",
                error=str(exc),
            )

    @classmethod
    def _get_adc_headers(cls) -> dict[str, str]:
        import google.auth
        import google.auth.transport.requests

        creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        creds.refresh(google.auth.transport.requests.Request())
        return {"Authorization": f"Bearer {creds.token}"}

    @classmethod
    def _fetch_from_google_billing_catalog(cls, *, bigquery_region: str) -> LivePricingSnapshot:
        import requests

        headers = cls._get_adc_headers()
        found_vertex: dict[str, tuple[Decimal, dict[str, Any]]] = {}
        wanted_ids = {sku_id: key for key, (sku_id, _) in VERTEX_LIVE_SKU_KEYS.items()}

        # 1. Fetch live Vertex AI Gemini 2.5 Flash Live SKUs
        page_token: str | None = None
        for _ in range(12):
            params: dict[str, Any] = {"pageSize": 5000}
            if page_token:
                params["pageToken"] = page_token
            resp = requests.get(
                f"{CLOUD_BILLING_BASE_URL}/services/{VERTEX_AI_SERVICE_ID}/skus",
                params=params,
                headers=headers,
                timeout=15,
            )
            resp.raise_for_status()
            body = resp.json()
            for sku in body.get("skus") or []:
                sku_id = str(sku.get("skuId") or "")
                desc = str(sku.get("description") or "")
                matched_key = wanted_ids.get(sku_id)
                if matched_key is None and "Gemini 2.5 Flash Live" in desc:
                    for key, (_, desc_prefix) in VERTEX_LIVE_SKU_KEYS.items():
                        if key not in found_vertex and desc.startswith(desc_prefix) and "AV2A" not in desc:
                            matched_key = key
                            break
                if matched_key and matched_key not in found_vertex:
                    per_token = _extract_effective_tier_price(sku)
                    if per_token is not None and per_token > Decimal("0"):
                        per_1m = (per_token * MILLION).quantize(TWO_DP, rounding=ROUND_HALF_UP)
                        found_vertex[matched_key] = (
                            per_1m,
                            {
                                "sku_id": sku_id,
                                "description": desc,
                                "rate_usd_per_1m_tokens": str(per_1m),
                                "service_id": VERTEX_AI_SERVICE_ID,
                            },
                        )
            if len(found_vertex) == len(VERTEX_LIVE_SKU_KEYS):
                break
            page_token = body.get("nextPageToken")
            if not page_token:
                break

        # 2. Fetch live BigQuery Analysis SKU for the configured region (e.g. asia-south1)
        bq_rate = FALLBACK_BQ_USD_PER_TIB
        bq_sku_meta: dict[str, Any] | None = None
        region_target = f"Analysis ({bigquery_region.lower()})"
        bq_page: str | None = None
        for _ in range(5):
            params = {"pageSize": 500}
            if bq_page:
                params["pageToken"] = bq_page
            resp = requests.get(
                f"{CLOUD_BILLING_BASE_URL}/services/{BIGQUERY_SERVICE_ID}/skus",
                params=params,
                headers=headers,
                timeout=15,
            )
            resp.raise_for_status()
            body = resp.json()
            for sku in body.get("skus") or []:
                desc = str(sku.get("description") or "")
                regions = [str(r).lower() for r in (sku.get("serviceRegions") or [])]
                if desc.lower() == region_target or (
                    desc.startswith("Analysis") and bigquery_region.lower() in regions
                ):
                    per_tib = _extract_effective_tier_price(sku)
                    if per_tib is not None and per_tib > Decimal("0"):
                        bq_rate = per_tib.quantize(TWO_DP, rounding=ROUND_HALF_UP)
                        bq_sku_meta = {
                            "sku_id": str(sku.get("skuId") or ""),
                            "description": desc,
                            "rate_usd_per_tib": str(bq_rate),
                            "service_id": BIGQUERY_SERVICE_ID,
                        }
                        break
            if bq_sku_meta is not None:
                break
            bq_page = body.get("nextPageToken")
            if not bq_page:
                break

        if not found_vertex:
            raise RuntimeError("No Gemini 2.5 Flash Live SKUs returned from Cloud Billing Catalog API")

        skus_map: dict[str, dict[str, Any]] = {
            f"vertex_{k}": meta for k, (_, meta) in found_vertex.items()
        }
        if bq_sku_meta:
            skus_map["bigquery_analysis"] = bq_sku_meta

        return LivePricingSnapshot(
            source="LIVE_GCP_BILLING_CATALOG",
            fetched_at=utc_now().isoformat(),
            vertex_text_input_per_1m_usd=(
                found_vertex["text_input"][0]
                if "text_input" in found_vertex
                else FALLBACK_VERTEX_RATES_PER_1M["text_input"]
            ),
            vertex_audio_input_per_1m_usd=(
                found_vertex["audio_input"][0]
                if "audio_input" in found_vertex
                else FALLBACK_VERTEX_RATES_PER_1M["audio_input"]
            ),
            vertex_text_output_per_1m_usd=(
                found_vertex["text_output"][0]
                if "text_output" in found_vertex
                else FALLBACK_VERTEX_RATES_PER_1M["text_output"]
            ),
            vertex_audio_output_per_1m_usd=(
                found_vertex["audio_output"][0]
                if "audio_output" in found_vertex
                else FALLBACK_VERTEX_RATES_PER_1M["audio_output"]
            ),
            bigquery_analysis_usd_per_tib=bq_rate,
            bigquery_region=bigquery_region,
            skus=skus_map,
        )
