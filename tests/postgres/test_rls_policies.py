"""PostgreSQL RLS integration tests. Skipped unless pointed at a provisioned disposable PG DB.

Provision as a trusted DBA: migrate schema, create non-superuser/non-BYPASSRLS role,
grant it schema/table privileges. Never run destructive fixture SQL against production.
"""
import os
import uuid

import pytest
from sqlalchemy import create_engine, text

URL = os.environ.get("DEMONS_EYE_RLS_TEST_DATABASE_URL")
ADMIN_URL = os.environ.get("DEMONS_EYE_RLS_ADMIN_URL")
pytestmark = pytest.mark.skipif(not URL, reason="PostgreSQL integration service/credentials not configured; no RLS pass claimed")


def _assert_disposable_test_database(url):
    from sqlalchemy.engine import make_url
    parsed = make_url(url)
    database = (parsed.database or "").lower()
    host = (parsed.host or "").lower()
    allowed_hosts = {"localhost", "127.0.0.1", "::1", "demon-pg-test"}
    if not (database.endswith("_test") or database.endswith("_disposable")) or host not in allowed_hosts:
        pytest.fail("Refusing destructive PostgreSQL test: database must end _test/_disposable and host must be loopback or the dedicated CI container.")


@pytest.fixture(scope="module")
def pg():
    _assert_disposable_test_database(URL)
    engine = create_engine(URL, pool_size=1, max_overflow=0, pool_reset_on_return="rollback")
    with engine.connect() as conn:
        role = conn.execute(text("SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user")).one()
        assert not role.rolsuper and not role.rolbypassrls, "RLS test must connect as non-superuser, non-BYPASSRLS role"
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def admin_pg():
    if not ADMIN_URL:
        pytest.fail("DEMONS_EYE_RLS_ADMIN_URL must point to a dedicated disposable test DB provisioning role")
    _assert_disposable_test_database(ADMIN_URL)
    engine = create_engine(ADMIN_URL, pool_pre_ping=True, pool_size=1, max_overflow=0)
    yield engine
    engine.dispose()


def test_tenant_isolation_foreign_keys_and_pool_reset(pg, admin_pg):
    from postgres_security import tenant_transaction

    expected_rls_tables = {"ideas", "idea_evaluations", "agent_findings", "research_sources", "enhanced_concepts", "pitch_packages", "uploads", "idea_graveyard", "bookmarks", "user_sessions", "notifications", "users", "community_ideas", "audit_logs"}
    with admin_pg.connect() as conn:
        policies = conn.execute(text("SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, count(p.policyname) AS policy_count FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace LEFT JOIN pg_policies p ON p.schemaname=n.nspname AND p.tablename=c.relname WHERE n.nspname='public' AND c.relname = ANY(:tables) GROUP BY c.relname,c.relrowsecurity,c.relforcerowsecurity"), {"tables": list(expected_rls_tables)}).mappings().all()
        installed = {row["relname"]: row for row in policies}
        assert set(installed) == expected_rls_tables, f"Missing PostgreSQL tables/policies: {expected_rls_tables - set(installed)}"
        for table in expected_rls_tables:
            assert installed[table]["relrowsecurity"], f"RLS not enabled: {table}"
            assert installed[table]["policy_count"] > 0, f"No policy installed: {table}"
            if table != "community_ideas":
                assert installed[table]["relforcerowsecurity"], f"FORCE RLS missing: {table}"

    user_a, user_b = uuid.uuid4(), uuid.uuid4()
    idea_a, idea_b = uuid.uuid4(), uuid.uuid4()
    try:
        # Provisioning/admin connection is isolated from the restricted runtime
        # role. It is only for disposable test fixtures and never application use.
        with admin_pg.begin() as conn:
            conn.execute(text("INSERT INTO users(id,email,password_hash,alias) VALUES (:id,:email,:hash,:alias)"), [{"id": user_a, "email": f"{user_a}@test.invalid", "hash": "scrypt:test-hash-placeholder", "alias": "A"}, {"id": user_b, "email": f"{user_b}@test.invalid", "hash": "scrypt:test-hash-placeholder", "alias": "B"}])
        with tenant_transaction(pg, user_a) as conn:
            conn.execute(text("INSERT INTO ideas(id,owner_user_id,title,idea) VALUES(:id,:owner,:title,:idea)"), {"id": idea_a, "owner": user_a, "title": "A", "idea": "A sufficiently descriptive test startup idea."})
        with tenant_transaction(pg, user_b) as conn:
            conn.execute(text("INSERT INTO ideas(id,owner_user_id,title,idea) VALUES(:id,:owner,:title,:idea)"), {"id": idea_b, "owner": user_b, "title": "B", "idea": "Another sufficiently descriptive startup idea."})
        with tenant_transaction(pg, user_a) as conn:
            assert conn.execute(text("SELECT id FROM ideas ORDER BY title")).scalars().all() == [idea_a]
            assert conn.execute(text("SELECT count(*) FROM ideas WHERE id=:id"), {"id": idea_b}).scalar_one() == 0
            rejected = conn.execute(text("INSERT INTO ideas(owner_user_id,title,idea) VALUES(:owner,'spoof','must be rejected') RETURNING id"), {"owner": user_b}).scalar_one_or_none()
            assert rejected is None, "FORCE RLS WITH CHECK must prevent inserting another tenant's record"
            # A compromised SQL statement can set custom GUCs. HMAC-verified
            # RLS must still deny a forged tenant context without the secret.
            conn.execute(text("SELECT set_config('app.user_id', :id, true), set_config('app.user_sig', 'forged', true)"), {"id": str(user_b)})
            assert conn.execute(text("SELECT count(*) FROM ideas")).scalar_one() == 0
        with tenant_transaction(pg, user_a) as conn:
            own_eval = uuid.uuid4()
            own_package = uuid.uuid4()
            conn.execute(text("INSERT INTO idea_evaluations(id,owner_user_id,idea_id,score,decision,report) VALUES(:id,:owner,:idea,80,'refine','{}'::jsonb)"), {"id": own_eval, "owner": user_a, "idea": idea_a})
            conn.execute(text("INSERT INTO pitch_packages(id,owner_user_id,idea_id,evaluation_id,package) VALUES(:id,:owner,:idea,:eval,'{}'::jsonb)"), {"id": own_package, "owner": user_a, "idea": idea_a, "eval": own_eval})
            conn.execute(text("INSERT INTO idea_graveyard(owner_user_id,idea_id,reason,revisit_when) VALUES(:owner,:idea,'test','later')"), {"owner": user_a, "idea": idea_a})
            conn.execute(text("INSERT INTO uploads(owner_user_id,idea_id,object_key,sha256,content_type,size_bytes) VALUES(:owner,:idea,'private/test','hash','text/plain',10)"), {"owner": user_a, "idea": idea_a})
            assert conn.execute(text("SELECT count(*) FROM pitch_packages WHERE owner_user_id=:owner"), {"owner": user_a}).scalar_one() == 1
            assert conn.execute(text("SELECT count(*) FROM pitch_packages WHERE owner_user_id=:owner"), {"owner": user_b}).scalar_one() == 0
            assert conn.execute(text("SELECT count(*) FROM idea_evaluations WHERE owner_user_id=:owner"), {"owner": user_b}).scalar_one() == 0
            assert conn.execute(text("SELECT count(*) FROM idea_graveyard WHERE owner_user_id=:owner"), {"owner": user_b}).scalar_one() == 0
            assert conn.execute(text("SELECT count(*) FROM uploads WHERE owner_user_id=:owner"), {"owner": user_b}).scalar_one() == 0
        # A cross-owner composite FK must reject a forged package relationship.
        with pytest.raises(Exception):
            with tenant_transaction(pg, user_a) as conn:
                conn.execute(text("INSERT INTO pitch_packages(owner_user_id,idea_id,evaluation_id,package) VALUES(:owner,:foreign,:evaluation,'{}'::jsonb)"), {"owner": user_a, "foreign": idea_b, "evaluation": own_eval})
        with tenant_transaction(pg, user_b) as conn:
            assert conn.execute(text("SELECT id FROM ideas ORDER BY title")).scalars().all() == [idea_b]
        # Restrictive app sessions must not bypass RLS even when the tenant
        # transaction helper is accidentally omitted.
        with pg.begin() as conn:
            assert conn.execute(text("SELECT count(*) FROM ideas")).scalar_one() == 0
        # Reused pooled connection must not inherit previous SET LOCAL tenant.
        with pg.begin() as conn:
            assert conn.execute(text("SELECT current_setting('app.user_id', true)")).scalar_one() in (None, "")
            assert conn.execute(text("SELECT current_setting('app.user_sig', true)")).scalar_one() in (None, "")
            assert conn.execute(text("SELECT count(*) FROM ideas")).scalar_one() == 0
        with pytest.raises(Exception):
            with tenant_transaction(pg, user_a) as conn:
                conn.execute(text("INSERT INTO idea_evaluations(owner_user_id,idea_id,score,decision,report) VALUES(:owner,:foreign,30,'rethink','{}'::jsonb)"), {"owner": user_a, "foreign": idea_b})
    finally:
        # FK cascades remove associated RLS test data. Requires explicit DBA
        # fixture cleanup grant; failure is an environmental/privilege failure.
        try:
            with admin_pg.begin() as conn:
                conn.execute(text("DELETE FROM users WHERE id IN (:a,:b)"), {"a": user_a, "b": user_b})
        except Exception as exc:
            pytest.fail(f"PostgreSQL test fixture cleanup unavailable; inspect disposable DB: {exc}")