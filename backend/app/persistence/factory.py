"""Factory selecting live GCP (Firestore + BigQuery) or offline SQLite test persistence."""

from app.core.config import Settings
from app.core.exceptions import ConfigurationError
from app.persistence.bigquery_repo import BigQueryAnalyticsRepository
from app.persistence.firestore_repo import FirestoreOperationalRepository
from app.persistence.interfaces import PersistenceBundle
from app.persistence.sqlite_repo import (
    SQLiteAnalyticsRepository,
    SQLiteConnectionManager,
    SQLiteOperationalRepository,
)


def create_persistence_bundle(settings: Settings) -> PersistenceBundle:
    """Instantiate configured persistence repositories.

    - `DATA_BACKEND=gcp` (default): Cloud Firestore + BigQuery via keyless ADC.
    - `DATA_BACKEND=sqlite`: Local SQLite strictly for offline unit tests.
    """
    if settings.data_backend == "gcp":
        operational = FirestoreOperationalRepository(
            project=settings.google_cloud_project,
            database=settings.firestore_database,
        )
        analytics = BigQueryAnalyticsRepository(
            project=settings.google_cloud_project,
            dataset=settings.bigquery_dataset,
            location=settings.bigquery_location,
        )
        return PersistenceBundle(
            mode="GCP_LIVE",
            operational=operational,
            analytics=analytics,
        )

    if settings.data_backend == "sqlite":
        mgr = SQLiteConnectionManager(settings.sqlite_db_path)
        return PersistenceBundle(
            mode="SQLITE_TEST",
            operational=SQLiteOperationalRepository(mgr),
            analytics=SQLiteAnalyticsRepository(mgr),
        )

    raise ConfigurationError(f"Unsupported DATA_BACKEND: {settings.data_backend}")
