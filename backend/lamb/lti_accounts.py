"""Local LTI writes. The caller owns the SQLite transaction and all eligibility checks."""
import sqlite3


def insert(connection, sql, values):
    result = connection.execute(sql, values)
    if result.rowcount != 1 or not result.lastrowid:
        raise sqlite3.IntegrityError("LTI record was not written")
    return result.lastrowid


def create_member(connection, prefix, organization_id, lms_user_id, email, name, now):
    user = insert(connection, f"""INSERT INTO {prefix}Creator_users
        (organization_id, user_email, user_name, user_type, user_config, lti_user_id,
         auth_provider, enabled, password_hash, role, created_at, updated_at)
        VALUES (?, ?, ?, 'creator', '{{}}', ?, 'lti_creator', 1, NULL, 'user', ?, ?)""",
        (organization_id, email, name, lms_user_id, now, now))
    insert(connection, f"""INSERT INTO {prefix}organization_roles
        (organization_id, user_id, role, created_at, updated_at)
        VALUES (?, ?, 'member', ?, ?)""", (organization_id, user, now, now))
    return user


def link(connection, prefix, lms_user_id, creator_id, email, now):
    row = connection.execute(f"""SELECT id FROM {prefix}lti_identity_links
        WHERE lms_user_id=? AND creator_user_id=?""", (lms_user_id, creator_id)).fetchone()
    if row:
        return row[0]
    return insert(connection, f"""INSERT INTO {prefix}lti_identity_links
        (lms_user_id, lms_email, creator_user_id, linked_at) VALUES (?, ?, ?, ?)""",
        (lms_user_id, email, creator_id, now))
