"""Team ownership, individual memberships and revocable invitations (schema 53)."""


def create(cursor, p):
    # The backing Creator has no login or password. It gives existing resource tables
    # a stable owner in the paying organization, independent of anyone's membership.
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}creator_teams (
        id INTEGER PRIMARY KEY REFERENCES {p}Creator_users(id) ON DELETE RESTRICT,
        organization_id INTEGER NOT NULL REFERENCES {p}organizations(id) ON DELETE RESTRICT,
        name TEXT NOT NULL, created_at INTEGER NOT NULL
    )""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}team_members (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        team_id INTEGER NOT NULL REFERENCES {p}creator_teams(id) ON DELETE CASCADE,
        actor_key TEXT NOT NULL, display_name TEXT NOT NULL,
        creator_user_id INTEGER REFERENCES {p}Creator_users(id) ON DELETE SET NULL,
        kind TEXT NOT NULL CHECK(kind IN ('creator', 'instructor', 'student')),
        role TEXT NOT NULL CHECK(role IN ('owner', 'member')),
        activity_id INTEGER,
        joined_at INTEGER NOT NULL, removed_at INTEGER, blocked_through INTEGER NOT NULL DEFAULT 0,
        CHECK((kind='student')=(activity_id IS NOT NULL)),
        CHECK(role!='owner' OR (kind!='student' AND removed_at IS NULL)),
        UNIQUE(team_id, actor_key)
    )""")
    cursor.execute(f"""CREATE UNIQUE INDEX IF NOT EXISTS {p}one_team_owner
        ON {p}team_members(team_id) WHERE role='owner'""")
    cursor.execute(f"""CREATE INDEX IF NOT EXISTS {p}member_teams
        ON {p}team_members(actor_key, removed_at, team_id)""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}team_invites (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        team_id INTEGER NOT NULL REFERENCES {p}creator_teams(id) ON DELETE CASCADE,
        activity_id INTEGER NOT NULL DEFAULT 0,
        code_digest TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL, revoked_at INTEGER
    )""")
    cursor.execute(f"""CREATE UNIQUE INDEX IF NOT EXISTS {p}current_team_invite
        ON {p}team_invites(team_id, activity_id) WHERE revoked_at IS NULL""")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}team_sessions (
        digest TEXT PRIMARY KEY,
        member_id INTEGER NOT NULL REFERENCES {p}team_members(id) ON DELETE CASCADE,
        creator_user_id INTEGER REFERENCES {p}Creator_users(id) ON DELETE CASCADE,
        lms_instance TEXT, issued_at INTEGER NOT NULL, expires_at INTEGER NOT NULL
    )""")
    cursor.execute(f"CREATE INDEX IF NOT EXISTS {p}member_sessions ON {p}team_sessions(member_id)")
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}team_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        team_id INTEGER NOT NULL REFERENCES {p}creator_teams(id) ON DELETE CASCADE,
        member_id INTEGER NOT NULL REFERENCES {p}team_members(id) ON DELETE RESTRICT,
        event TEXT NOT NULL, resource TEXT, status INTEGER NOT NULL, created_at INTEGER NOT NULL
    )""")
    cursor.execute(f"CREATE INDEX IF NOT EXISTS {p}team_history ON {p}team_events(team_id, id DESC)")
    # User-management workflows must not convert an internal owner into a person's login.
    cursor.execute(f"""CREATE TRIGGER IF NOT EXISTS {p}preserve_team_identity
        BEFORE UPDATE OF user_email, organization_id, auth_provider, user_type, role, enabled, password_hash, lti_user_id
        ON {p}Creator_users WHEN OLD.auth_provider='team' AND (
            NEW.user_email IS NOT OLD.user_email OR NEW.organization_id IS NOT OLD.organization_id
            OR NEW.auth_provider IS NOT OLD.auth_provider OR NEW.user_type IS NOT OLD.user_type
            OR NEW.role IS NOT OLD.role OR NEW.enabled IS NOT OLD.enabled
            OR NEW.password_hash IS NOT OLD.password_hash OR NEW.lti_user_id IS NOT OLD.lti_user_id)
        BEGIN SELECT RAISE(ABORT, 'Team accounts have no personal credentials'); END""")
    cursor.execute(f"""CREATE TRIGGER IF NOT EXISTS {p}preserve_team_owner
        BEFORE DELETE ON {p}Creator_users WHEN OLD.auth_provider='team'
        BEGIN SELECT RAISE(ABORT, 'Remove a team through team management'); END""")
