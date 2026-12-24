"""Read-only, organization-scoped Team directory. Never resolve a workspace here."""
from fastapi import HTTPException

from lamb.list_query import page_data, page_filter, search_slot, search_terms, window
from lamb.teams.service import connection


def list_teams(db, organization_id, *, search, limit, offset):
    window(limit, offset)
    with search_slot(search), connection(db) as (c, p):
        c.execute("BEGIN")
        conditions = ["t.organization_id=?"]
        values = [organization_id]
        filtering = search_terms(c, ["t.name"], search, conditions)
        source = f"FROM {p}creator_teams t"
        total, page, params = page_filter(c, source, "WHERE " + " AND ".join(conditions), values,
                                          "t.id", "t.name COLLATE NOCASE, t.id", limit, offset, filtering)
        rows = c.execute(f"""
            SELECT t.id AS team_id, t.name,
                   (SELECT COUNT(*) FROM {p}team_members m
                    WHERE m.team_id=t.id AND m.removed_at IS NULL) AS member_count
            {source} {page}
        """, params)
        return page_data([dict(row) for row in rows], total, limit, offset, {"search": search}, "name", "asc")


def list_members(db, organization_id, team_id, *, limit, offset):
    """Check the host and read the roster in the same snapshot. Guests have no local account."""
    window(limit, offset)
    with connection(db) as (c, p):
        c.execute("BEGIN")
        host = c.execute(f"SELECT 1 FROM {p}creator_teams WHERE organization_id=? AND id=?",
                         (organization_id, team_id)).fetchone()
        if not host:
            raise HTTPException(404, "Team not found")
        scope = f"FROM {p}team_members WHERE team_id=? AND removed_at IS NULL"
        total = c.execute("SELECT COUNT(*) " + scope, (team_id,)).fetchone()[0]
        rows = c.execute(f"""
            SELECT display_name, CASE WHEN co_owner THEN 'owner' ELSE role END AS role {scope}
            ORDER BY role='owner' DESC, display_name COLLATE NOCASE, id LIMIT ? OFFSET ?
        """, (team_id, limit, offset))
        return page_data([dict(row) for row in rows], total, limit, offset, {}, "display_name", "asc")
