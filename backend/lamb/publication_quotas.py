"""Historical schema for migration 49. Existing limit rows are preserved."""


def create_tables(cursor, p):
    # A user override belongs to this organization only. Keep both out of user-editable settings.
    cursor.execute(f"""CREATE TABLE IF NOT EXISTS {p}publication_limits (
        organization_id INTEGER NOT NULL REFERENCES {p}organizations(id) ON DELETE CASCADE,
        creator_id INTEGER REFERENCES {p}Creator_users(id) ON DELETE CASCADE,
        max_published_assistants INTEGER NOT NULL CHECK(max_published_assistants>=0),
        UNIQUE(organization_id, creator_id))""")
    cursor.execute(f"""CREATE UNIQUE INDEX IF NOT EXISTS {p}publication_org_default
        ON {p}publication_limits(organization_id) WHERE creator_id IS NULL""")
