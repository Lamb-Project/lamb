"""Add identity references without replacing any pre-1.0 table or historical id."""
def migrate(c, p):
    def columns(table):
        return {r[1] for r in c.execute(f"PRAGMA table_info({p}{table})")}

    # Very early installations may have only the upgrade ledger and chat tables.
    if not {"auth_provider", "lti_user_id", "organization_id"} <= columns("Creator_users"):
        return
    if "config" not in columns("organizations"):
        return
    for sql in (
        """CREATE TABLE {p}lms_origins (
            id INTEGER PRIMARY KEY, declared_id TEXT NOT NULL UNIQUE CHECK(length(trim(declared_id))>0))""",
        "ALTER TABLE {p}organizations ADD COLUMN lms_origin_id INTEGER REFERENCES {p}lms_origins(id)",
        # 1 while an organization from before the upgrade waits for the global administrator.
        "ALTER TABLE {p}organizations ADD COLUMN lms_review INTEGER NOT NULL DEFAULT 0",
        "UPDATE {p}organizations SET lms_review=1",
        "ALTER TABLE {p}organizations ADD COLUMN lms_last_refused TEXT",
        """CREATE TABLE {p}lms_unlinked (
            organization_id INTEGER NOT NULL REFERENCES {p}organizations(id) ON DELETE CASCADE,
            kind TEXT NOT NULL, record_id INTEGER NOT NULL, declared_id TEXT NOT NULL,
            PRIMARY KEY (organization_id,kind,record_id,declared_id))""",
        "CREATE UNIQUE INDEX {p}org_origin ON {p}organizations(id,lms_origin_id)",
        "CREATE UNIQUE INDEX {p}creator_org ON {p}Creator_users(id,organization_id)",
        """CREATE TABLE {p}lms_identities (
            id INTEGER PRIMARY KEY, origin_id INTEGER NOT NULL REFERENCES {p}lms_origins(id),
            lms_user_id TEXT NOT NULL CHECK(length(trim(lms_user_id))>0),
            UNIQUE(origin_id,lms_user_id), UNIQUE(id,origin_id))""",
        """CREATE TABLE {p}lti_creators (
            creator_user_id INTEGER PRIMARY KEY, organization_id INTEGER NOT NULL,
            origin_id INTEGER NOT NULL, identity_id INTEGER NOT NULL, UNIQUE(organization_id,identity_id),
            FOREIGN KEY(creator_user_id,organization_id) REFERENCES {p}Creator_users(id,organization_id) ON DELETE CASCADE,
            FOREIGN KEY(organization_id,origin_id) REFERENCES {p}organizations(id,lms_origin_id),
            FOREIGN KEY(identity_id,origin_id) REFERENCES {p}lms_identities(id,origin_id))""",
        """CREATE TRIGGER {p}lms_personal_kind BEFORE UPDATE OF auth_provider,lti_user_id,role ON {p}Creator_users
           WHEN EXISTS (SELECT 1 FROM {p}lti_creators WHERE creator_user_id=OLD.id)
             AND (NEW.auth_provider IS NOT 'lti_creator' OR NEW.role='admin' OR NEW.lti_user_id IS NOT OLD.lti_user_id)
           BEGIN SELECT RAISE(ABORT,'Invalid personal LTI account'); END""",
    ):
        c.execute(sql.format(p=p))

    activity = {"resource_link_id", "organization_id", "owner_email"} <= columns("lti_activities")
    teams = "actor_key" in columns("team_members")
    if activity:
        for sql in (
            "CREATE UNIQUE INDEX {p}activity_org ON {p}lti_activities(id,organization_id)",
            """CREATE TABLE {p}lms_activities (
                activity_id INTEGER PRIMARY KEY, organization_id INTEGER NOT NULL, origin_id INTEGER NOT NULL,
                lms_link_id TEXT NOT NULL CHECK(length(trim(lms_link_id))>0),
                owner_id INTEGER, configured_by INTEGER, UNIQUE(origin_id,lms_link_id), UNIQUE(activity_id,origin_id),
                FOREIGN KEY(activity_id,organization_id) REFERENCES {p}lti_activities(id,organization_id) ON DELETE CASCADE,
                FOREIGN KEY(organization_id,origin_id) REFERENCES {p}organizations(id,lms_origin_id),
                FOREIGN KEY(owner_id,organization_id) REFERENCES {p}Creator_users(id,organization_id),
                FOREIGN KEY(configured_by,origin_id) REFERENCES {p}lms_identities(id,origin_id))""",
            """CREATE TABLE {p}lms_instructors (
                activity_id INTEGER NOT NULL, origin_id INTEGER NOT NULL, identity_id INTEGER NOT NULL,
                verified_at INTEGER NOT NULL, PRIMARY KEY(activity_id,identity_id),
                FOREIGN KEY(activity_id,origin_id) REFERENCES {p}lms_activities(activity_id,origin_id) ON DELETE CASCADE,
                FOREIGN KEY(identity_id,origin_id) REFERENCES {p}lms_identities(id,origin_id))""",
            """CREATE TABLE {p}lms_students (
                id INTEGER PRIMARY KEY, activity_id INTEGER NOT NULL REFERENCES {p}lti_activities(id) ON DELETE CASCADE,
                lms_user_id TEXT NOT NULL CHECK(length(trim(lms_user_id))>0), UNIQUE(activity_id,lms_user_id))""",
        ):
            c.execute(sql.format(p=p))
    if teams:
        c.execute(f"""CREATE TRIGGER {p}team_has_one_origin BEFORE UPDATE OF lms_origin_id ON {p}organizations
            WHEN OLD.lms_origin_id IS NOT NULL AND NEW.lms_origin_id IS NOT OLD.lms_origin_id AND EXISTS (
                SELECT 1 FROM {p}creator_teams WHERE organization_id=OLD.id)
            BEGIN SELECT RAISE(ABORT,'An existing Team has a fixed origin'); END""")
        c.execute(f"ALTER TABLE {p}team_members ADD COLUMN identity_id INTEGER REFERENCES {p}lms_identities(id)")
        if activity:
            workshop_schema(c, p)
        c.execute(f"""ALTER TABLE {p}team_members ADD COLUMN co_owner INTEGER NOT NULL DEFAULT 0
                      CHECK(co_owner=0 OR (co_owner=1 AND kind='instructor' AND role='member'))""")
        c.execute(f"CREATE UNIQUE INDEX {p}team_identity ON {p}team_members(team_id,identity_id)")
    for op in ("INSERT", "UPDATE"):
        def guard(table, condition):
            c.execute(f"""CREATE TRIGGER {p}{table}_scope_{op} BEFORE {op} ON {p}{table}
                      WHEN {condition} BEGIN SELECT RAISE(ABORT,'Inconsistent LMS assignment'); END""")

        guard("lti_creators", f"""NOT EXISTS (SELECT 1 FROM {p}Creator_users u
              JOIN {p}lms_identities i ON i.id=NEW.identity_id AND i.lms_user_id=u.lti_user_id
              WHERE u.id=NEW.creator_user_id AND u.auth_provider='lti_creator' AND u.role!='admin')
              OR EXISTS (SELECT 1 FROM {p}lms_unlinked WHERE kind='creator' AND record_id=NEW.creator_user_id)""")
        c.execute(f"""CREATE TRIGGER {p}lms_no_global_{op} BEFORE {op} ON {p}Creator_users
            WHEN NEW.auth_provider='lti_creator' AND NEW.role='admin'
            BEGIN SELECT RAISE(ABORT,'An LTI account cannot be a global administrator'); END""")
        if teams:
            guard("creator_teams", f"""NOT EXISTS (SELECT 1 FROM {p}Creator_users
                WHERE id=NEW.id AND organization_id=NEW.organization_id AND auth_provider='team')""")
            guard("team_members", f"""(NEW.identity_id IS NOT NULL AND (NEW.kind!='instructor' OR NOT EXISTS (
                 SELECT 1 FROM {p}creator_teams t JOIN {p}organizations o ON o.id=t.organization_id
                 JOIN {p}lms_identities i ON i.origin_id=o.lms_origin_id
                 WHERE t.id=NEW.team_id AND i.id=NEW.identity_id)))
                 OR (NEW.kind='student' AND NEW.removed_at IS NULL)
                 OR (NEW.co_owner=1 AND NEW.identity_id IS NULL)
                 OR (NEW.identity_id IS NOT NULL AND EXISTS (
                      SELECT 1 FROM {p}lti_creators x WHERE x.creator_user_id=NEW.creator_user_id
                       AND x.identity_id!=NEW.identity_id))""")
            guard("team_events", f"""NOT EXISTS (SELECT 1 FROM {p}team_members m
                WHERE m.id=NEW.member_id AND m.team_id=NEW.team_id AND m.kind!='student')""")
    if activity and "lms_user_id" in columns("lti_activity_users"):
        c.execute(f"""INSERT INTO {p}lms_students(activity_id,lms_user_id)
            SELECT DISTINCT u.activity_id,u.lms_user_id FROM {p}lti_activity_users u
            JOIN {p}lti_activities a ON a.id=u.activity_id
            WHERE length(trim(u.lms_user_id))>0 AND COALESCE(u.is_instructor,0)=0""")


def workshop_schema(c, p):
    # Resource APIs already store their owner in Creator_users. One disabled internal
    # owner per workshop keeps its work separate from the staff and other courses.
    c.execute(f"""CREATE TABLE {p}workshop_spaces (
        activity_id INTEGER PRIMARY KEY REFERENCES {p}lti_activities(id) ON DELETE CASCADE,
        team_id INTEGER NOT NULL REFERENCES {p}creator_teams(id),
        user_id INTEGER NOT NULL UNIQUE REFERENCES {p}Creator_users(id))""")
    for action in ("INSERT", "UPDATE"):
        c.execute(f"""CREATE TRIGGER {p}workshop_host_{action} BEFORE {action} ON {p}workshop_spaces
            WHEN NOT EXISTS (SELECT 1 FROM {p}lms_activities a JOIN {p}lti_activities l ON l.id=a.activity_id
              JOIN {p}Creator_users u ON u.organization_id=a.organization_id
              WHERE a.activity_id=NEW.activity_id AND l.activity_type='teams' AND a.owner_id=NEW.team_id
                AND u.id=NEW.user_id AND u.auth_provider='team' AND u.enabled=0
                AND NOT EXISTS (SELECT 1 FROM {p}creator_teams t WHERE t.id=u.id))
            BEGIN SELECT RAISE(ABORT,'Inconsistent workshop owner'); END""")
    c.execute(f"""CREATE TABLE {p}workshop_sessions (
        digest TEXT PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES {p}lms_students(id) ON DELETE CASCADE,
        display_name TEXT NOT NULL, instance TEXT NOT NULL, expires_at INTEGER NOT NULL)""")
    c.execute(f"""CREATE TABLE {p}workshop_events (
        id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES {p}lms_students(id) ON DELETE CASCADE,
        display_name TEXT NOT NULL, event TEXT NOT NULL, resource TEXT, status INTEGER NOT NULL, created_at INTEGER NOT NULL)""")
    c.execute(f"CREATE INDEX {p}workshop_actor ON {p}workshop_events(student_id,id)")
    # Existing guest hashes cannot identify a student in a different classroom.
    # Preserve the old logs and end the old grants, requiring a new launch.
    c.execute(f"""UPDATE {p}team_invites SET revoked_at=CAST(strftime('%s','now') AS INTEGER)
        WHERE activity_id<>0 AND revoked_at IS NULL""")
    c.execute(f"""UPDATE {p}team_members SET removed_at=CAST(strftime('%s','now') AS INTEGER)
        WHERE kind='student' AND removed_at IS NULL""")
