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
    # 4: people, their voice profiles (encrypted) and recent match scores (design 7.3, 13).
    """
    CREATE TABLE people (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        created_ms INTEGER NOT NULL
    ) STRICT;
    CREATE TABLE voice_profiles (
        person_id TEXT PRIMARY KEY REFERENCES people (id) ON DELETE CASCADE,
        model TEXT NOT NULL,
        samples INTEGER NOT NULL,
        sealed BLOB NOT NULL,
        updated_ms INTEGER NOT NULL
    ) STRICT;
    CREATE TABLE match_scores (
        id INTEGER PRIMARY KEY,
        person_id TEXT NOT NULL REFERENCES people (id) ON DELETE CASCADE,
        at_ms INTEGER NOT NULL,
        score REAL NOT NULL,
        margin REAL NOT NULL,
        accepted INTEGER NOT NULL
    ) STRICT;
    CREATE INDEX match_scores_person ON match_scores (person_id, at_ms);
    """,
    # 5: whether a person is a child, whose enrolment an administrator confirms (design 7.3).
    """
    ALTER TABLE people ADD COLUMN child INTEGER NOT NULL DEFAULT 0;
    """,
    # 6: display clients' pairings (design 12, ADR-009); tokens are kept hashed.
    """
    CREATE TABLE display_pairings (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        token_hash BLOB NOT NULL UNIQUE,
        created_ms INTEGER NOT NULL,
        last_used_ms INTEGER
    ) STRICT;
    """,
    # 7: what each pairing's display client last said of itself, so that the panel can show
    # and set it while it is offline; forgotten after a configurable time (design 12, 13).
    """
    CREATE TABLE display_seen (
        pairing_id INTEGER PRIMARY KEY REFERENCES display_pairings (id) ON DELETE CASCADE,
        hello TEXT NOT NULL,
        commands TEXT NOT NULL,
        seen_ms INTEGER NOT NULL
    ) STRICT;
    """,
    # 8: monitoring tokens for /api/health and /metrics (ADR-022 point 6); kept hashed.
    """
    CREATE TABLE monitoring_tokens (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        token_hash BLOB NOT NULL UNIQUE,
        created_ms INTEGER NOT NULL,
        last_used_ms INTEGER
    ) STRICT;
    """,
    # 9: request traces (ADR-022 point 1), with the retention of design 13.
    """
    CREATE TABLE trace_spans (
        trace_id TEXT NOT NULL,
        span_id TEXT PRIMARY KEY,
        parent_id TEXT,
        name TEXT NOT NULL,
        start_ms INTEGER NOT NULL,
        duration_us INTEGER NOT NULL,
        status TEXT NOT NULL,
        attributes TEXT NOT NULL
    ) STRICT;
    CREATE INDEX trace_spans_trace ON trace_spans (trace_id);
    CREATE INDEX trace_spans_roots ON trace_spans (start_ms) WHERE parent_id IS NULL;
    """,
    # 10: debug capture (design 13): requests' transcripts and audio, both encrypted.
    """
    CREATE TABLE captures (
        trace_id TEXT PRIMARY KEY,
        character_id TEXT NOT NULL,
        at_ms INTEGER NOT NULL,
        text BLOB NOT NULL,
        audio BLOB,
        audio_ms INTEGER,
        truncated INTEGER NOT NULL
    ) STRICT;
    CREATE INDEX captures_at ON captures (at_ms);
    """,
    # 11: two-step sign-in and passkeys (ADR-027): each account's sealed secret, hashed recovery
    # codes, and its passkeys' public keys.
    """
    CREATE TABLE account_two_step (
        account_id INTEGER PRIMARY KEY REFERENCES accounts (id) ON DELETE CASCADE,
        secret BLOB NOT NULL,
        last_step INTEGER NOT NULL,
        created_ms INTEGER NOT NULL
    ) STRICT;
    CREATE TABLE account_recovery_codes (
        account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
        code_hash BLOB NOT NULL,
        PRIMARY KEY (account_id, code_hash)
    ) STRICT;
    CREATE TABLE account_passkeys (
        id INTEGER PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
        credential_id BLOB NOT NULL UNIQUE,
        credential BLOB NOT NULL,
        name TEXT NOT NULL,
        host TEXT NOT NULL,
        created_ms INTEGER NOT NULL,
        last_used_ms INTEGER
    ) STRICT;
    CREATE INDEX account_passkeys_account ON account_passkeys (account_id);
    """,
    # 12: feedback on replies (design 13), each report encrypted.
    """
    CREATE TABLE feedback (
        id INTEGER PRIMARY KEY,
        at_ms INTEGER NOT NULL,
        done INTEGER NOT NULL,
        report BLOB NOT NULL
    ) STRICT;
    CREATE INDEX feedback_at ON feedback (at_ms);
    """,
    # 13: where each display client is, as the administrator sets it: Home Assistant's device ID
    # of its own satellite, or an area ID (design 12, ADR-009).
    """
    ALTER TABLE display_pairings ADD COLUMN satellite_device_id TEXT;
    ALTER TABLE display_pairings ADD COLUMN area_id TEXT;
    """,
    # 14: the one small note that a module may keep for itself, such as up to when reminders are
    # done (ADR-034). It is no setting, so it is neither shown, exported nor in the audit log.
    """
    CREATE TABLE module_notes (
        module TEXT PRIMARY KEY,
        note TEXT NOT NULL
    ) STRICT;
    """,
)
