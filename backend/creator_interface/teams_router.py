"""Manage Team membership from a personal Creator session."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from lamb.auth_context import AuthContext, get_auth_context
from lamb.database_manager import LambDatabaseManager
from lamb.teams import service as teams, workspace


def private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(tags=["Teams"], dependencies=[Depends(private)])
Caller = Annotated[AuthContext, Depends(get_auth_context)]
db = LambDatabaseManager()


class Creation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(strict=True)


class NewTeam(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)


class JoinCode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=96)


def organization(auth, slug):
    auth.require_org_admin()
    org = db.get_organization_by_slug(slug) if slug else auth.organization
    if not org or not auth.is_system_admin and auth.organization.get("id") != org["id"]:
        raise HTTPException(404, "Organization unavailable")
    return org


@router.get("/admin/org-admin/settings/teams")
def settings(auth: Caller, org: str | None = None):
    return {"enabled": teams.enabled(organization(auth, org).get("config"))}


@router.put("/admin/org-admin/settings/teams")
def set_creation(auth: Caller, body: Creation, org: str | None = None):
    target = organization(auth, org)
    teams.set_enabled(db, target["id"], body.enabled)
    return {"enabled": body.enabled}


@router.get("/teams")
def my_teams(auth: Caller):
    return teams.mine(db, teams.person(auth))


@router.post("/teams", status_code=201)
def create_team(auth: Caller, body: NewTeam):
    return teams.create(db, teams.person(auth), body.name)


@router.post("/teams/join")
def join_team(auth: Caller, body: JoinCode):
    return teams.join(db, teams.person(auth), body.code)


@router.post("/teams/{team_id}/session", status_code=201)
def enter_team(auth: Caller, team_id: int):
    return workspace.enter(db, auth, team_id)


@router.get("/teams/session")
def team_session(auth: Caller):
    return workspace.require_workspace(auth).profile()


@router.delete("/teams/session", status_code=204)
def leave_team(auth: Caller):
    workspace.leave(db, workspace.require_workspace(auth))


@router.get("/teams/{team_id}")
def team_members(auth: Caller, team_id: int):
    return teams.details(db, teams.person(auth), team_id)


@router.post("/teams/{team_id}/invitation", status_code=201)
def invite(auth: Caller, team_id: int):
    return {"code": teams.invite(db, teams.person(auth), team_id)}


@router.delete("/teams/{team_id}/invitation", status_code=204)
def withdraw_invitation(auth: Caller, team_id: int):
    teams.invite(db, teams.person(auth), team_id, revoke=True)


@router.delete("/teams/{team_id}/members/{member_id}", status_code=204)
def remove_member(auth: Caller, team_id: int, member_id: int):
    teams.remove(db, teams.person(auth), team_id, member_id)


@router.get("/teams/{team_id}/history")
def changes(auth: Caller, team_id: int, before: int | None = Query(None, ge=1)):
    return teams.history(db, teams.person(auth), team_id, before)
