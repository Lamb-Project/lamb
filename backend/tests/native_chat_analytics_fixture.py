"""Small SQLite projections for testing the analytics query and authorization boundary."""
def create_reports(db,p=""):
    db.execute(f"CREATE TABLE {p}conversation_attachments (conversation_id TEXT, message_id TEXT, mime TEXT)")
    db.execute(f"""CREATE TABLE {p}activity_chat_reports (
        id TEXT, user_id INTEGER, title TEXT, created_at INTEGER, updated_at INTEGER,
        chat TEXT, assistant_id INTEGER, activity_id INTEGER, display_name TEXT)""")


def create_reviewer(db,p=""):
    db.execute(f"CREATE TABLE {p}lti_activities(id,organization_id,status,chat_visibility_enabled,owner_email)")
    db.execute(f"INSERT INTO {p}lti_activities VALUES (1,9,'active',1,'teacher')")
    db.execute(f"CREATE TABLE {p}activity_instructors(activity_id,creator_user_id,verified_at)")
    db.execute(f"CREATE TABLE {p}lms_instructors(activity_id,origin_id,identity_id,active)")
    db.execute(f"CREATE TABLE {p}lti_creators(creator_user_id,origin_id,identity_id)")
    # Organization, owner address, Creator user id, and the start of the 180-day window.
    return (9,"teacher",1,0)
