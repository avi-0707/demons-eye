"""Tenant-owned DEMON'S EYE schema, immutable artifacts, restrictive RLS, and public projection."""
from alembic import op
import sqlalchemy as sa

revision = "20261205_01"
down_revision = None
branch_labels = None
depends_on = None


def _tenant_policy(table):
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (owner_user_id = private.current_tenant_id()) WITH CHECK (owner_user_id = private.current_tenant_id())")
    op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO demon_runtime")


def upgrade():
    # This migration must be executed by a privileged migration identity,
    # separate from the runtime role. Never grant the migration owner to app.
    op.execute("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='demon_runtime') THEN CREATE ROLE demon_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS; END IF; END $$")
    op.execute("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='demon_owner') THEN CREATE ROLE demon_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS; END IF; END $$")
    op.execute("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='community_reader') THEN CREATE ROLE community_reader NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS; END IF; END $$")
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
    op.execute("CREATE SCHEMA IF NOT EXISTS private AUTHORIZATION demon_owner")
    op.execute("GRANT USAGE ON SCHEMA private TO demon_owner")
    op.execute("REVOKE ALL ON SCHEMA private FROM PUBLIC")
    op.execute("REVOKE ALL ON SCHEMA private FROM demon_runtime, community_reader")
    op.execute("CREATE TABLE private.rls_context_secret (singleton BOOLEAN PRIMARY KEY DEFAULT true CHECK (singleton), secret BYTEA NOT NULL)")
    op.execute("ALTER TABLE private.rls_context_secret OWNER TO demon_owner")
    op.execute("GRANT SELECT ON private.rls_context_secret TO demon_owner")
    op.execute("REVOKE ALL ON private.rls_context_secret FROM PUBLIC, demon_runtime")
    op.execute("GRANT SELECT ON private.rls_context_secret TO demon_owner")
    op.execute("CREATE OR REPLACE FUNCTION private.current_tenant_id() RETURNS uuid LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, private AS $$ DECLARE tenant text; supplied text; expected text; secret bytea; BEGIN tenant := NULLIF(current_setting('app.user_id', true), ''); supplied := NULLIF(current_setting('app.user_sig', true), ''); IF tenant IS NULL OR supplied IS NULL THEN RETURN NULL; END IF; SELECT rls_context_secret.secret INTO secret FROM private.rls_context_secret WHERE singleton=true; IF secret IS NULL OR octet_length(secret) < 32 THEN RETURN NULL; END IF; expected := encode(public.hmac(convert_to(tenant, 'UTF8'), secret, 'sha256'), 'hex'); IF supplied = expected THEN RETURN tenant::uuid; END IF; RETURN NULL; EXCEPTION WHEN invalid_text_representation THEN RETURN NULL; END $$")
    op.execute("ALTER FUNCTION private.current_tenant_id() OWNER TO demon_owner")
    op.execute("REVOKE ALL ON FUNCTION private.current_tenant_id() FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA private TO demon_runtime")
    op.execute("GRANT EXECUTE ON FUNCTION private.current_tenant_id() TO demon_runtime")
    op.execute("COMMENT ON TABLE private.rls_context_secret IS 'Provision exactly one 32+ byte secret out-of-band from the secrets manager; never store the secret in migration source.'")
    op.create_table("users",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("email", sa.String(254), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=False), sa.Column("alias", sa.String(50), nullable=False),
        sa.Column("is_admin", sa.Boolean(), nullable=False, server_default=sa.false()), sa.Column("disabled", sa.Boolean(), nullable=False, server_default=sa.false()), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("length(password_hash) >= 20", name="ck_users_password_hash"))
    owned_parent = ["owner_user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), False]
    op.create_table("ideas", sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")), sa.Column(owned_parent[0], owned_parent[1], owned_parent[2], nullable=False), sa.Column("title", sa.String(120), nullable=False), sa.Column("idea", sa.Text(), nullable=False), sa.Column("status", sa.String(32), nullable=False, server_default="active"), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.CheckConstraint("char_length(idea) BETWEEN 12 AND 10000", name="ck_ideas_content_length"))
    op.create_unique_constraint("uq_ideas_id_owner", "ideas", ["id", "owner_user_id"])
    op.create_index("ix_ideas_owner_updated", "ideas", ["owner_user_id", "updated_at"])
    op.create_table("idea_evaluations", sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")), sa.Column("owner_user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("idea_id", sa.Uuid(as_uuid=True), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.Column("score", sa.SmallInteger(), nullable=False), sa.Column("decision", sa.String(32), nullable=False), sa.Column("report", sa.JSON(), nullable=False), sa.ForeignKeyConstraint(["idea_id", "owner_user_id"], ["ideas.id", "ideas.owner_user_id"], ondelete="CASCADE", name="fk_evaluations_owned_idea"), sa.UniqueConstraint("id", "owner_user_id", name="uq_evaluation_owner"), sa.CheckConstraint("score BETWEEN 0 AND 100", name="ck_evaluation_score"))
    op.create_index("ix_evaluations_owner_idea_created", "idea_evaluations", ["owner_user_id", "idea_id", "created_at"])
    op.create_table("agent_findings", sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")), sa.Column("owner_user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("evaluation_id", sa.Uuid(as_uuid=True), nullable=False), sa.Column("agent_id", sa.String(32), nullable=False), sa.Column("finding", sa.JSON(), nullable=False), sa.ForeignKeyConstraint(["evaluation_id", "owner_user_id"], ["idea_evaluations.id", "idea_evaluations.owner_user_id"], ondelete="CASCADE"), sa.UniqueConstraint("evaluation_id", "agent_id"))
    op.create_table("research_sources", sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")), sa.Column("owner_user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("evaluation_id", sa.Uuid(as_uuid=True), nullable=False), sa.Column("url", sa.Text(), nullable=False), sa.Column("title", sa.Text(), nullable=False), sa.Column("accessed_at", sa.DateTime(timezone=True), nullable=False), sa.Column("publication_date", sa.Date(), nullable=True), sa.Column("snippet", sa.Text(), nullable=False), sa.Column("content_hash", sa.String(64), nullable=False), sa.ForeignKeyConstraint(["evaluation_id", "owner_user_id"], ["idea_evaluations.id", "idea_evaluations.owner_user_id"], ondelete="CASCADE"), sa.UniqueConstraint("evaluation_id", "content_hash"))
    op.create_table("enhanced_concepts", sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")), sa.Column("owner_user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("idea_id", sa.Uuid(as_uuid=True), nullable=False), sa.Column("evaluation_id", sa.Uuid(as_uuid=True), nullable=False), sa.Column("concept", sa.JSON(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.ForeignKeyConstraint(["idea_id", "owner_user_id"], ["ideas.id", "ideas.owner_user_id"], ondelete="CASCADE"), sa.ForeignKeyConstraint(["evaluation_id", "owner_user_id"], ["idea_evaluations.id", "idea_evaluations.owner_user_id"], ondelete="CASCADE"), sa.UniqueConstraint("evaluation_id"))
    op.create_table("pitch_packages", sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")), sa.Column("owner_user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("idea_id", sa.Uuid(as_uuid=True), nullable=False), sa.Column("evaluation_id", sa.Uuid(as_uuid=True), nullable=False), sa.Column("package", sa.JSON(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.ForeignKeyConstraint(["idea_id", "owner_user_id"], ["ideas.id", "ideas.owner_user_id"], ondelete="CASCADE"), sa.ForeignKeyConstraint(["evaluation_id", "owner_user_id"], ["idea_evaluations.id", "idea_evaluations.owner_user_id"], ondelete="CASCADE"), sa.UniqueConstraint("evaluation_id"))
    op.create_table("uploads", sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")), sa.Column("owner_user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("idea_id", sa.Uuid(as_uuid=True), nullable=False), sa.Column("object_key", sa.Text(), nullable=False, unique=True), sa.Column("sha256", sa.String(64), nullable=False), sa.Column("content_type", sa.String(128), nullable=False), sa.Column("size_bytes", sa.BigInteger(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.ForeignKeyConstraint(["idea_id", "owner_user_id"], ["ideas.id", "ideas.owner_user_id"], ondelete="CASCADE"), sa.CheckConstraint("size_bytes BETWEEN 1 AND 10485760", name="ck_upload_size"))
    op.create_table("idea_graveyard", sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")), sa.Column("owner_user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("idea_id", sa.Uuid(as_uuid=True), nullable=False, unique=True), sa.Column("reason", sa.Text(), nullable=False), sa.Column("revisit_when", sa.Text(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.ForeignKeyConstraint(["idea_id", "owner_user_id"], ["ideas.id", "ideas.owner_user_id"], ondelete="CASCADE"))
    op.create_table("community_ideas", sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")), sa.Column("source_idea_id", sa.Uuid(as_uuid=True), nullable=False, unique=True), sa.Column("creator_alias", sa.String(50)), sa.Column("projection", sa.JSON(), nullable=False), sa.Column("public_score", sa.SmallInteger()), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.Column("withdrawn_at", sa.DateTime(timezone=True)), sa.ForeignKeyConstraint(["source_idea_id"], ["ideas.id"], ondelete="CASCADE"), sa.CheckConstraint("public_score IS NULL OR public_score BETWEEN 0 AND 100", name="ck_public_score"))
    op.create_table("bookmarks", sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")), sa.Column("owner_user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("community_idea_id", sa.Uuid(as_uuid=True), sa.ForeignKey("community_ideas.id", ondelete="CASCADE"), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.UniqueConstraint("owner_user_id", "community_idea_id"))
    op.create_table("user_sessions", sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True), sa.Column("owner_user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("session_digest", sa.String(64), nullable=False, unique=True), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False), sa.Column("revoked_at", sa.DateTime(timezone=True)))
    op.create_table("notifications", sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")), sa.Column("owner_user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("body", sa.JSON(), nullable=False), sa.Column("read_at", sa.DateTime(timezone=True)), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_table("audit_logs", sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True), sa.Column("actor_user_id", sa.Uuid(as_uuid=True)), sa.Column("action", sa.String(80), nullable=False), sa.Column("resource_id", sa.Uuid(as_uuid=True)), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    for table in ("ideas", "idea_evaluations", "agent_findings", "research_sources", "enhanced_concepts", "pitch_packages", "uploads", "idea_graveyard", "bookmarks", "user_sessions", "notifications"):
        _tenant_policy(table)
    op.execute("ALTER TABLE users ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE users FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY users_self ON users USING (id = private.current_tenant_id()) WITH CHECK (id = private.current_tenant_id())")
    op.execute("REVOKE ALL ON users FROM PUBLIC")
    op.execute("GRANT SELECT ON users TO demon_runtime")
    op.execute("GRANT UPDATE (alias, password_hash) ON users TO demon_runtime")
    op.execute("GRANT INSERT (id,email,password_hash,alias) ON users TO demon_runtime")
    op.execute("ALTER TABLE community_ideas ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE community_ideas FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY community_public_read ON community_ideas FOR SELECT TO demon_runtime, community_reader USING (withdrawn_at IS NULL)")
    op.execute("CREATE POLICY community_owner_insert ON community_ideas FOR INSERT TO demon_runtime WITH CHECK (EXISTS (SELECT 1 FROM ideas i WHERE i.id=source_idea_id AND i.owner_user_id=private.current_tenant_id()))")
    op.execute("CREATE POLICY community_owner_update ON community_ideas FOR UPDATE TO demon_runtime USING (EXISTS (SELECT 1 FROM ideas i WHERE i.id=source_idea_id AND i.owner_user_id=private.current_tenant_id())) WITH CHECK (EXISTS (SELECT 1 FROM ideas i WHERE i.id=source_idea_id AND i.owner_user_id=private.current_tenant_id()))")
    op.execute("REVOKE ALL ON community_ideas FROM PUBLIC")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON community_ideas TO demon_runtime")
    op.execute("GRANT SELECT ON community_ideas TO community_reader")
    op.execute("ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit_logs FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY audit_self ON audit_logs USING (actor_user_id IS NULL OR actor_user_id=private.current_tenant_id()) WITH CHECK (actor_user_id IS NULL OR actor_user_id=private.current_tenant_id())")
    op.execute("REVOKE ALL ON audit_logs FROM PUBLIC")
    op.execute("GRANT INSERT, SELECT ON audit_logs TO demon_runtime")
    op.execute("GRANT USAGE, SELECT ON SEQUENCE audit_logs_id_seq TO demon_runtime")
    op.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA public TO demon_runtime")
    op.execute("COMMENT ON ROLE demon_runtime IS 'Restricted app role: never grant superuser/BYPASSRLS; use SET LOCAL app.user_id inside every authenticated transaction.'")


def downgrade():
    op.execute("DROP POLICY IF EXISTS audit_self ON audit_logs")
    for table in ("community_ideas", "notifications", "user_sessions", "bookmarks", "idea_graveyard", "uploads", "pitch_packages", "enhanced_concepts", "research_sources", "agent_findings", "idea_evaluations", "ideas", "users", "audit_logs"):
        op.drop_table(table)
    op.execute("DROP FUNCTION IF EXISTS private.current_tenant_id()")
    op.execute("DROP TABLE IF EXISTS private.rls_context_secret")
    op.execute("DROP SCHEMA IF EXISTS private")
    # Roles are external infrastructure principals and may be shared by other
    # deployments. Never drop them implicitly as a schema downgrade side effect.