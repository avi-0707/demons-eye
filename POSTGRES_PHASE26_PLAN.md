# PostgreSQL Phase 2.6 — preflight and RLS architecture review

**Status:** PLAN APPROVED; INSTALLATION NOT STARTED. The user explicitly approved the documented plan and said they will arrange an elevated administrator session. The current session is still not elevated. No PostgreSQL package has been installed, no service/firewall/database has been changed, and no PostgreSQL tests have run. Approval is not elevation; installation must wait for an authorized elevated session.

## Preservation boundary

- SQLite remains the local/default application database (`demon_app.py` opens SQLite); this phase does not change application configuration or backend.
- No live SQLite database was copied into PostgreSQL or modified. Keep `demons_eye.sqlite3` and the protected pre-Phase-2 backup untouched.
- Any future rehearsal must use a separate SQLite copy, synthetic PostgreSQL accounts, and a database whose name ends `_test` or `_disposable`.
- Bind PostgreSQL exclusively to loopback. Do not create a public firewall allow rule or router/NAT forwarding.

## Windows preflight (2026-12-06)

| Check | Result |
|---|---|
| OS / architecture | Windows 11 Home Single Language, 64-bit, AMD64 |
| Free system-drive space | 56.31 GB on `C:` at preflight; sufficient for a minimal test-only install, subject to installer size and user-selected components |
| Current process elevation | Not Administrator (`deabh`); cannot authorize or complete machine-level install |
| Existing PostgreSQL services/processes | No matching Windows service or process found |
| Local PostgreSQL tools | `docker`, `psql`, `pg_ctl`, `initdb`, and `createdb` not found on PATH |
| Listeners | No listener on TCP 5432 or 55432 detected |
| Package catalog | `winget` lists `PostgreSQL.PostgreSQL.17`, version `17.12-2`; catalog search is not an installation or binary-signature verification |

Official distribution links:

- PostgreSQL Windows download guidance: <https://www.postgresql.org/download/windows/> — identifies the interactive installer certified/distributed by EDB (the installer is hosted by EDB, not PostgreSQL community servers).
- EDB package catalog: <https://www.enterprisedb.com/downloads/postgres-postgresql-downloads> — select PostgreSQL **17.12**, **Windows x86-64**; page presents checksums.
- PostgreSQL upstream Windows platform table currently lists PostgreSQL 17 tested on Windows Server 2022/2019, and says comparable desktop releases may work. Windows 11 Home is not in the tested table, so the proposed install is best-effort local development/testing only.

Before install, an administrator must download from the official EDB catalog, verify the displayed checksum/signature against the downloaded installer, confirm the PostgreSQL 17 Windows x86-64 package, and review the installer screens. Do not accept optional StackBuilder downloads or unrelated components.

## Proposed local disposable installation plan (approval required)

This plan is deliberately a **per-user/manual disposable cluster**, not a production installation. A Windows administrator must approve each privileged choice before proceeding.

| Item | Proposed choice |
|---|---|
| Product | EDB-certified PostgreSQL 17.12 x86-64 interactive installer from the official links above |
| Install directory | `C:\PostgreSQL\17` (administrator-selected; avoid an existing PostgreSQL path) |
| Data directory | `C:\PostgreSQL\17\data-phase26-test` (empty, newly initialized, access limited to the selected service identity and local administrators) |
| Local port | TCP `55432` to avoid default 5432 collisions; verify it is free immediately before install/start |
| Service identity | Dedicated local standard Windows account `pg_phase26_test` with “Log on as a service”, no interactive logon, no admin membership; grant filesystem access only to this instance's data and install requirements. If installer cannot support this safely, stop and have the admin choose a least-privilege built-in service identity explicitly—never run the server as an everyday user or broad administrator. |
| Database authentication | `scram-sha-256`; unique high-entropy bootstrap superuser password stored in a password manager, never in the repository/command history. After setup, create a disposable test DB and distinct migration, runtime, and fixture roles; no role credentials shared with the app or production. |
| Bind address | `listen_addresses = '127.0.0.1,::1'` (or only `127.0.0.1` if IPv6 loopback is not needed). Inspect effective `SHOW listen_addresses` and `ss`/Windows listener output before tests. `pg_hba.conf`: loopback-only `host` lines with `scram-sha-256`; reject all non-loopback hosts. |
| Firewall | No inbound allow rule. If installer/admin adds a PostgreSQL rule, disable/remove it. Windows Defender Firewall should block inbound TCP 55432; local loopback test traffic must work. Never use `0.0.0.0`, LAN IP binding, port forwarding, or public network exposure. |
| Startup | Manual start only; service startup type **Manual** (not Automatic). Start only for a test session; stop service after tests. |
| Database | `demons_eye_phase26_test` only; synthetic accounts/data only. Never name/use the live SQLite database as a target. |
| Cleanup | Stop service; preserve test reports if needed; as administrator uninstall the PostgreSQL 17 package via Windows Installed Apps/EDB uninstaller, then separately remove the dedicated data directory only after verifying its exact path and that it contains no needed test artifacts. Remove only the dedicated `pg_phase26_test` service account when no longer used. Check and remove any install-created firewall rules; verify service/listener/tools are absent. Do not delete the project, SQLite database, protected backup, or other PostgreSQL installations. |

No approval is implied by this plan. No installation action should be run until an administrator explicitly approves this plan (or supplies revised choices) and a privileged install session is available.

## HMAC tenant-context threat model

### Current implementation and key access

`postgres_security.py:tenant_transaction` reads `DEMONS_EYE_RLS_CONTEXT_SECRET` from the process environment, computes HMAC-SHA256 over the tenant UUID, and transmits both `app.user_id` and `app.user_sig` using transaction-local `set_config`. The migration creates `private.rls_context_secret`, and a `SECURITY DEFINER` PostgreSQL function owned by `demon_owner` verifies the HMAC. The runtime role is intended to execute that function but not read the secret table. The SQLite application currently does not use this code; SQLite stays default.

The intended key location is an external secret manager, injected into the application process environment at runtime. In the checked-in CI draft it is a static test string in workflow YAML; that is test-only but source-visible and must not be copied to production. No production secret is present/provisioned by this phase. Anyone able to read process environment, application deployment configuration, crash dumps, or process memory can obtain the key. `demon_runtime` should not receive SQL `SELECT` rights on the secret table, but this alone does not protect a secret that the application signer already holds.

### Attacks and boundaries

| Threat / capability | Result in current HMAC design |
|---|---|
| SQL client sets arbitrary `app.user_id` without a valid signature | Verifier should return NULL and row policies should fail closed, assuming the migration and function work as intended. This has not been tested on PostgreSQL. |
| Attacker has arbitrary SQL under `demon_runtime`, but cannot read signer key | They can set any GUC and replay any signature they already know; they cannot calculate a new UUID's HMAC from a sound secret. However, the runtime session can invoke exposed app-side signing paths only if it can reach them; DB itself has no access to the Python key. |
| SQL injection can invoke tenant-aware application operation with caller-chosen user ID | If app routes/services trust that ID or expose signer calls without binding to authenticated session identity, attacker can ask the process to mint a valid signature for another tenant. HMAC does not stop this. If each operation binds tenant exclusively to a server-validated principal and injection cannot alter that identity, this may limit cross-tenant access, but is defense-in-depth, not a guarantee against arbitrary SQL execution. |
| Compromised application process / code execution / environment read | Full signing key and authenticated sessions are available; attacker can sign arbitrary tenant IDs and use DB runtime access. HMAC provides no protection against a compromised signer. Assume all tenants accessible to the service are compromised. |
| Key disclosure | Attacker can forge all tenant signatures until rotation; rotate out-of-band and revoke/replace key. Existing signed GUCs are transaction-local, but any copied signatures may be replayed while key/role remains valid. HMAC has no expiry or user/session binding. |
| Pool reuse | `set_config(..., true)` is transaction-local and SQLAlchemy returns connections with rollback-on-return, which should clear it at transaction end. Exceptions/connection lifecycle mistakes and session-level `SET` can still leak or poison state. Must test on actual pooled PostgreSQL under runtime role, including rollback, exception, reuse, and direct `set_config`. |
| Missing context | Verifier returns NULL on absent signature/tenant/secret, and equality policies should expose no tenant rows; verify every protected table, including write checks, on the real server. |

### Architecture choices

1. **Trusted application-issued context (current direction):** easiest for this monolithic Flask app; DB enforces owner filtering even if a query forgets a predicate. A signer key held by the same app is not a barrier against app compromise or SQL injection that can influence tenant selection. Good only as defense-in-depth when server-authenticated identity is immutable through the request and all queries use tightly scoped repositories. Keep SQLite now; do not claim independent trust.
2. **Separately controlled identity/signing service:** can improve isolation if it validates a signed/short-lived user session independently, authorizes a specific tenant/operation, and exposes only a narrow issuance interface. Do not let the SQL-capable application request arbitrary tenant signatures. Bind proof to DB role, tenant, request/transaction nonce, short expiry and audience, with replay controls. The database must verify claims through a constrained mechanism. This adds operational complexity and still does not protect data from a fully compromised application that legitimately reads it; a confused-deputy API is a risk.
3. **Per-tenant PostgreSQL identities:** the strongest straightforward database authentication boundary for arbitrary SQL: each tenant has a distinct DB principal and policy binds rows to `current_user`/a protected role mapping. It is not practical for the current one-process, many-user Flask app (credential lifecycle, pool per tenant, role scale, account provisioning, public data); do not introduce without a redesign. A shared app role cannot become a per-tenant identity merely by setting a GUC.
4. **Database-enforced RLS:** valuable defense against omitted tenant predicates and ordinary SQL running as the restricted role, but RLS is not an identity source. Table owners, superusers, `BYPASSRLS`, unsafe `SECURITY DEFINER`, role switching, and spoofable context can defeat it. It cannot stop a compromised trusted app that can authenticate users and read their data.

### Recommendation for this repository

Keep SQLite as the application backend. Do not deploy the current PostgreSQL scaffold. First implement a tenant-aware repository layer and immutable server-authenticated principal flow. For a future PostgreSQL service, use a dedicated non-owner `demon_runtime` with no `BYPASSRLS`, FORCE RLS, least-privilege grants, parameterized SQL, transaction-local context, and isolated public-projection role. Treat RLS as defense-in-depth, not as protection from app compromise. Prefer removing the DIY HMAC verifier unless a separately reviewed issuer/verification protocol is implemented. If defending against arbitrary SQL injection crossing tenants is a hard requirement, choose a real identity boundary (separate tenant DB identities or an independently controlled authorization service that cannot sign arbitrary IDs) and test its failure modes. Production acceptance requires adversarial review and PostgreSQL tests as the restricted role.

## Required work after explicit administrator approval

1. Recheck free space, port 55432, services, and installed products immediately before install. Download/verify the EDB PostgreSQL 17 x86-64 package and keep its checksum in the installation record.
2. Install only to the paths/table above, with local-only binding, SCRAM auth, manual start, no inbound firewall opening, and the agreed least-privilege service account. Record installer/version/config/effective listen sockets. Abort on any non-loopback bind or unexpected service/port.
3. Create `demons_eye_phase26_test` and separate migration/runtime/fixture identities. Review the migration and CI-fixture defect before running any migration. Fix fixture setup so runtime-role tests exercise all protected reads/writes; no fixture role superuser/BYPASSRLS shortcut for assertions. Use only synthetic users. Run Alembic upgrade, catalog/privilege checks, tests for A/B isolation, arbitrary `set_config`, missing/forged context, pool reuse, rollback, and restricted-role grants. Run downgrade/upgrade only in this DB.
4. Create a separate SQLite copy with `scripts/sqlite_backup.py`, verify it, and implement/review an explicit ETL before import. Import only into the dedicated PG test DB. Reconcile every source row, ownership mapping, evaluations/history, packages, projections, bookmarks, audit/legacy handling, relationships/FKs, and content hashes. Do not perform production cutover.
5. Stop the PostgreSQL service after execution. Keep logs/report; cleanup only the dedicated test installation/database/account as authorized. The SQLite app and protected backup remain in place throughout.

## Results at this gate

- Installation plan: **APPROVED by user**; authorization does not confer Windows administrator privileges.
- Installation: **NOT PERFORMED — current user/session is not elevated**. The user will arrange an elevated administrator session.
- PostgreSQL migration, live RLS, role restrictions, pool reuse, forged-context attacks: **NOT RUN**.
- PostgreSQL data import/reconciliation: **NOT RUN**. Existing Phase 2.5 artifact is a SQLite-only source inventory, not a destination reconciliation.
- SQLite remains the application's database. The live database SHA-256 remains `e3348a447063a9bfd5fec4db6474d62e65c4a92f7b3389f84a1bd7ed84c2d863` and protected backup SHA-256 remains `c685853ddd11ffa456c0fa5f1db3319fc425a91daaa9358d4275d8a8622bdfa9`; both currently pass `integrity_check`, have zero foreign-key violations, and retain one account. Existing regression results remain 20 passed/1 PostgreSQL skipped and 19 unittest passed; the PostgreSQL skip is not a pass.