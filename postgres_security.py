"""PostgreSQL connection/tenant safeguards. Integration tests require real PostgreSQL."""
import os
import hashlib
import hmac
from contextlib import contextmanager
from urllib.parse import urlsplit


def create_restricted_engine(database_url=None):
    from sqlalchemy import create_engine

    url = database_url or os.environ.get("DEMONS_EYE_DATABASE_URL")
    if not url or not url.startswith("postgresql+"):
        raise RuntimeError("Set DEMONS_EYE_DATABASE_URL to PostgreSQL using the restricted demon_runtime role.")
    from urllib.parse import urlsplit
    username = urlsplit(url).username
    if username != "demon_runtime":
        raise RuntimeError("PostgreSQL runtime DSN must authenticate as the dedicated demon_runtime role; migration/admin roles are prohibited.")
    return create_engine(url, pool_pre_ping=True, pool_reset_on_return="rollback", pool_size=5, max_overflow=5, future=True)


@contextmanager
def tenant_transaction(engine, authenticated_user_id):
    """Set signed, transaction-local tenant context; a bare custom GUC is forgeable."""
    if not authenticated_user_id:
        raise PermissionError("Authenticated tenant identity is required.")
    secret = os.environ.get("DEMONS_EYE_RLS_CONTEXT_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError("DEMONS_EYE_RLS_CONTEXT_SECRET must be provisioned by the DBA and kept in the secret manager.")
    tenant_id = str(authenticated_user_id)
    signature = hmac.new(secret.encode("utf-8"), tenant_id.encode("utf-8"), hashlib.sha256).hexdigest()
    from sqlalchemy import text

    with engine.begin() as connection:
        connection.execute(text("SELECT set_config('app.user_id', :user_id, true), set_config('app.user_sig', :signature, true)"), {"user_id": tenant_id, "signature": signature})
        yield connection


def public_projection_transaction(engine):
    """Anonymous community reads use a dedicated role, not the tenant private-data role."""
    role = os.environ.get("DEMONS_EYE_COMMUNITY_DATABASE_URL")
    username = urlsplit(role).username if role else None
    if not role or username != "community_reader":
        raise RuntimeError("Configure a distinct, narrowly permissioned community_reader PostgreSQL connection.")
    from sqlalchemy import create_engine, text

    public_engine = create_engine(role, pool_pre_ping=True, pool_reset_on_return="rollback", pool_size=2, max_overflow=2, future=True)
    try:
        with public_engine.begin() as connection:
            connection.execute(text("SET LOCAL ROLE community_reader"))
            yield connection
    finally:
        public_engine.dispose()