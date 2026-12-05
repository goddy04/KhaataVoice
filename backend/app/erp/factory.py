"""Factory instantiating the configured ERPIntegrationAdapter (Live Odoo 19.0)."""

from app.core.config import Settings
from app.erp.interfaces import ERPIntegrationAdapter
from app.erp.odoo_adapter import OdooERPAdapter


def create_erp_adapter(settings: Settings) -> ERPIntegrationAdapter | None:
    """Create the live Odoo ERP adapter when Odoo settings are configured."""
    if not settings.odoo_configured:
        return None
    return OdooERPAdapter(
        url=settings.odoo_url,
        db=settings.odoo_db,
        username=settings.odoo_username,
        password=settings.odoo_password,
        timeout_seconds=settings.odoo_timeout_seconds,
    )
