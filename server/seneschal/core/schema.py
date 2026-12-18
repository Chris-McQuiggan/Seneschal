"""Ordered database migrations, tracked with `PRAGMA user_version` (ADR-017).

Append only: never edit a released migration. Instants are epoch milliseconds (ADR-002).
"""

MIGRATIONS: tuple[str, ...] = (
    # 1: settings and the audit log.
    """
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_ms INTEGER NOT NULL
    ) STRICT;
    CREATE TABLE audit (
        id INTEGER PRIMARY KEY,
        at_ms INTEGER NOT NULL,
        actor TEXT NOT NULL,
        action TEXT NOT NULL,
        detail TEXT NOT NULL
    ) STRICT;
    CREATE INDEX audit_at ON audit (at_ms);
    """,
    # 2: the data key, secrets, admin accounts, sessions and the first-account setup code
    # (ADR-023).
    """
    CREATE TABLE keys (
        name TEXT PRIMARY KEY,
        wrapped BLOB NOT NULL,
        created_ms INTEGER NOT NULL
    ) STRICT;
    CREATE TABLE secrets (
        name TEXT PRIMARY KEY,
        value BLOB NOT NULL,
        updated_ms INTEGER NOT NULL
    ) STRICT;
    CREATE TABLE accounts (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        password_hash TEXT NOT NULL,
        created_ms INTEGER NOT NULL,
        password_changed_ms INTEGER NOT NULL
    ) STRICT;
    CREATE TABLE sessions (
        id_hash BLOB PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
        csrf TEXT NOT NULL,
        created_ms INTEGER NOT NULL,
        last_used_ms INTEGER NOT NULL
    ) STRICT;
    CREATE INDEX sessions_account ON sessions (account_id);
    CREATE TABLE setup_code (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        code_hash BLOB NOT NULL,
        created_ms INTEGER NOT NULL
    ) STRICT;
    """,
    # 3: companion services' pairing tokens, stored hashed (design 4.3, 13).
    """
    CREATE TABLE companion_pairings (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,
        name TEXT NOT NULL,
        token_hash BLOB NOT NULL UNIQUE,
        local INTEGER NOT NULL,
        created_ms INTEGER NOT NULL,
        last_used_ms INTEGER
    ) STRICT;
    """,
)
