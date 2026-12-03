"""Authenticated administration API. Human approval is not an agent command."""
import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from lamb.auth_context import AuthContext, get_auth_context
from .store import Store

router = APIRouter(prefix='/control', tags=['Administrative proposals'])


def store_for():
    return Store()


async def call(method, *args, **kwargs):
    try:
        return await run_in_threadpool(method, *args, **kwargs)
    except PermissionError as error:
        raise HTTPException(403, str(error)) from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    except (RuntimeError, OSError, sqlite3.Error):
        raise HTTPException(503, 'Administrative storage is unavailable; no success is confirmed') from None


def human_only(request):
    # This is an ASGI scope property set by the in-process client, not a header
    # that an HTTP caller or an LLM can set or remove.
    if request.scope.get('lamb.agent'):
        raise HTTPException(403, 'Only the human review surface may approve an administrative change')


async def body(request, allowed, required=()):
    raw = await request.body()
    if len(raw) > 131072:
        raise HTTPException(400, 'Administrative request is too large')
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError):
        raise HTTPException(400, 'Expected a JSON object') from None
    if not isinstance(data, dict) or set(data) - set(allowed) or set(required) - set(data):
        # FastAPI's default validation response includes rejected input values.
        # Deliberately do not echo unknown secret-bearing fields or request bodies.
        raise HTTPException(400, 'Use only the documented administrative fields')
    return data


@router.get('/menu')
async def menu(mode: str = 'org-admin', org: str | None = None,
               auth: AuthContext = Depends(get_auth_context), store=Depends(store_for)):
    return await call(store.menu, auth.user['id'], mode, org)


@router.get('/settings/{section}')
async def settings(section: str, mode: str = 'org-admin', org: str | None = None,
                   auth: AuthContext = Depends(get_auth_context), store=Depends(store_for)):
    return await call(store.read, auth.user['id'], section, mode, org)


@router.get('/forms/{name}')
async def form(name: str, mode: str = 'org-admin', org: str | None = None,
               auth: AuthContext = Depends(get_auth_context), store=Depends(store_for)):
    return await call(store.form, auth.user['id'], name, mode, org)


@router.post('/proposals')
async def prepare(request: Request, auth: AuthContext = Depends(get_auth_context), store=Depends(store_for)):
    data = await body(request, {'section', 'changes', 'mode', 'org'}, {'section', 'changes'})
    if (not isinstance(data['section'], str) or not isinstance(data.get('mode', 'org-admin'), str)
            or not isinstance(data.get('org', ''), (str, type(None)))):
        raise HTTPException(400, 'Invalid administrative area or organization')
    return await call(store.prepare, auth.user['id'], data['section'], data['changes'],
                      mode=data.get('mode', 'org-admin'), org=data.get('org'),
                      source_session=request.scope.get('lamb.agent_session', ''))


@router.get('/changes/{change_id}')
async def change(change_id: str, auth: AuthContext = Depends(get_auth_context), store=Depends(store_for)):
    return await call(store.get, auth.user['id'], change_id)


@router.get('/changes/{change_id}/review')
async def review(change_id: str, request: Request, auth: AuthContext = Depends(get_auth_context), store=Depends(store_for)):
    human_only(request)
    return await call(store.human_review, auth.user['id'], change_id)


@router.post('/changes/{change_id}/approve')
async def approve(change_id: str, request: Request, auth: AuthContext = Depends(get_auth_context), store=Depends(store_for)):
    human_only(request)
    data = await body(request, {'digest', 'acknowledged_fields', 'review_nonce'},
                      {'digest', 'acknowledged_fields', 'review_nonce'})
    fields = data['acknowledged_fields']
    if not isinstance(fields, list) or not all(isinstance(item, str) for item in fields):
        raise HTTPException(400, 'Acknowledge every named changed option')
    if not all(isinstance(data[key], str) and len(data[key]) <= 200 for key in ('digest', 'review_nonce')):
        raise HTTPException(400, 'Use the current human review to approve this proposal')
    return await call(store.approve, auth.user['id'], change_id, data['digest'], fields,
                      review_nonce=data['review_nonce'])


@router.post('/changes/{change_id}/reject')
async def reject(change_id: str, request: Request, auth: AuthContext = Depends(get_auth_context), store=Depends(store_for)):
    human_only(request)
    return await call(store.reject, auth.user['id'], change_id)
