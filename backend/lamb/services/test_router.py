"""Test scenarios and evaluation API router.

Mounted at /creator/assistant/{assistant_id}/tests/
"""

from __future__ import annotations

from lamb.teacher_access import require_inspection
from fastapi import APIRouter, Depends, HTTPException, Request

from lamb.auth_context import AuthContext, get_auth_context
from lamb.services.test_service import TestService
from creator_interface.request_data import invalid, read_object, text_fields
from lamb.logging_config import get_logger

logger = get_logger(__name__, component="TEST")

router = APIRouter(tags=["Tests"])


# ------------------------------------------------------------------
# Scenarios
# ------------------------------------------------------------------

def _scenario_fields(body: dict, *, create=False) -> dict:
    text_fields(body, "title", "description", "scenario_type", "expected_behavior", "message")
    if create or "title" in body:
        title = body.get("title", "").strip()
        if not title:
            invalid("title", "Give this test case a title.")
        body["title"] = title
    if "message" in body:
        if "messages" in body:
            invalid("messages", "Provide either a single message or a list of messages.")
        body["messages"] = [{"role": "user", "content": body.pop("message").strip()}]
    if create or "messages" in body:
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            invalid("messages", "Provide at least one test message.")
        for i, message in enumerate(messages, 1):
            if (not isinstance(message, dict)
                    or message.get("role") not in ("user", "assistant", "system")
                    or not isinstance(message.get("content"), str)
                    or not message["content"].strip()):
                invalid("messages", f"Test message {i} needs a user, assistant or system role and nonempty text.")
    tags = body.get("tags")
    if tags is not None and (not isinstance(tags, list) or not all(isinstance(t, str) for t in tags)):
        invalid("tags", "Use a list of text tags for the test case.")
    if not create and not body.keys() & {"title", "messages", "expected_behavior", "description", "scenario_type", "tags"}:
        invalid("body", "Provide test case fields to update.")
    return body


@router.post("/assistant/{assistant_id}/tests/scenarios")
async def create_scenario(
    assistant_id: int,
    request: Request,
    auth: AuthContext = Depends(get_auth_context),
):
    """Create a test scenario for an assistant."""
    auth.require_assistant_access(assistant_id, level="owner")
    body = _scenario_fields(await read_object(request), create=True)

    svc = TestService()
    result = svc.create_scenario(
        assistant_id=assistant_id,
        title=body["title"],
        messages=body["messages"],
        created_by=auth.user["email"],
        description=body.get("description", ""),
        scenario_type=body.get("scenario_type", "single_turn"),
        expected_behavior=body.get("expected_behavior", ""),
        tags=body.get("tags"),
    )
    from lamb.teams.workspace import created
    created(auth, result.get("id"))
    return result


@router.get("/assistant/{assistant_id}/tests/scenarios")
async def list_scenarios(
    assistant_id: int,
    auth: AuthContext = Depends(get_auth_context),
):
    """List test scenarios for an assistant."""
    require_inspection(auth, assistant_id)
    svc = TestService()
    return svc.list_scenarios(assistant_id)


@router.get("/assistant/{assistant_id}/tests/scenarios/{scenario_id}")
async def get_scenario(
    assistant_id: int,
    scenario_id: str,
    auth: AuthContext = Depends(get_auth_context),
):
    """Get a test scenario."""
    require_inspection(auth, assistant_id)
    svc = TestService()
    scenario = svc.get_scenario(scenario_id)
    if not scenario or scenario["assistant_id"] != assistant_id:
        raise HTTPException(status_code=404, detail="Scenario not found")
    return scenario


@router.put("/assistant/{assistant_id}/tests/scenarios/{scenario_id}")
async def update_scenario(
    assistant_id: int,
    scenario_id: str,
    request: Request,
    auth: AuthContext = Depends(get_auth_context),
):
    """Update a test scenario."""
    auth.require_assistant_access(assistant_id, level="owner")
    svc = TestService()
    scenario = svc.get_scenario(scenario_id)
    if not scenario or scenario["assistant_id"] != assistant_id:
        raise HTTPException(status_code=404, detail="Scenario not found")
    body = _scenario_fields(await read_object(request))
    if not svc.update_scenario(scenario_id, body):
        raise HTTPException(status_code=404, detail="Scenario not found")
    return {"success": True}


@router.delete("/assistant/{assistant_id}/tests/scenarios/{scenario_id}")
async def delete_scenario(
    assistant_id: int,
    scenario_id: str,
    auth: AuthContext = Depends(get_auth_context),
):
    """Delete a test scenario."""
    auth.require_assistant_access(assistant_id, level="owner")
    svc = TestService()
    scenario = svc.get_scenario(scenario_id)
    if not scenario or scenario["assistant_id"] != assistant_id:
        raise HTTPException(status_code=404, detail="Scenario not found")
    if not svc.delete_scenario(scenario_id):
        raise HTTPException(status_code=404, detail="Scenario not found")
    return {"success": True}


# ------------------------------------------------------------------
# Test runs
# ------------------------------------------------------------------

@router.post("/assistant/{assistant_id}/tests/run")
async def run_tests(
    assistant_id: int,
    request: Request,
    auth: AuthContext = Depends(get_auth_context),
):
    """Run test scenarios for an assistant.

    Body (optional):
        {"scenario_id": "uuid"}  — run a specific scenario
        {}                       — run all scenarios
    """
    auth.require_assistant_access(assistant_id, level="owner")
    body = await read_object(request, optional=True)
    # A bad selector must never turn a single test into an all-scenarios run.
    if "scenario_id" not in body and body.keys() - {"debug_bypass", "request_id"}:
        invalid("scenario_id", "Use scenario_id for a single test or an empty object to run all cases.")
    if "scenario_id" in body and (not isinstance(body["scenario_id"], str) or not body["scenario_id"].strip()):
        invalid("scenario_id", "Choose a saved test case or omit scenario_id to run all cases.")
    if "debug_bypass" in body and type(body["debug_bypass"]) is not bool:
        invalid("debug_bypass", "Use true or false for debug_bypass.")
    if "request_id" in body and (not body.get("scenario_id") or not isinstance(body["request_id"], str)
                                 or not body["request_id"].strip()):
        invalid("request_id", "Use a UUID request_id with a single test case.")

    svc = TestService()
    scenario_id = body.get("scenario_id")
    debug_bypass = body.get("debug_bypass", False)

    if scenario_id:
        scenario = svc.get_scenario(scenario_id)
        if not scenario or scenario["assistant_id"] != assistant_id:
            raise HTTPException(status_code=404, detail="Scenario not found")
        from lamb.services.test_service import ScenarioFailure, run_summary

        request_id = body.get('request_id')

        async def execute():
            try:
                return await svc.run_scenario(
                    assistant_id=assistant_id, scenario_id=scenario_id,
                    messages=scenario["messages"], auth=auth, debug_bypass=debug_bypass,
                    **({"request_id": request_id} if request_id else {}),
                )
            except ScenarioFailure as exc:
                raise HTTPException(exc.status_code, str(exc)) from exc

        if request_id:
            import uuid
            from lamb.aac.turn_lock import TurnLock
            try:
                request_id = str(uuid.UUID(request_id))
            except (ValueError, TypeError, AttributeError):
                invalid('request_id', 'request_id must be a UUID')
            # Requests with the same key never dispatch two completions concurrently.
            with TurnLock('test-run:' + request_id, namespace='test'):
                existing = svc.get_run(request_id)
                if existing:
                    if existing['assistant_id'] != assistant_id or existing['scenario_id'] != scenario_id:
                        raise HTTPException(409, 'Request identifier is already used')
                    snapshot = existing.get("assistant_snapshot") or {}
                    previous_mode = snapshot.get("debug_bypass", snapshot.get("llm") == "debug-bypass")
                    if previous_mode != debug_bypass:
                        raise HTTPException(409, "Request identifier is already used")
                    return run_summary(existing)
                return await execute()
        return await execute()
    else:
        results = await svc.run_all_scenarios(assistant_id, auth, debug_bypass=debug_bypass)
        return {"runs": results, "count": len(results)}


@router.get("/assistant/{assistant_id}/tests/runs")
async def list_runs(
    assistant_id: int,
    limit: int = 50,
    auth: AuthContext = Depends(get_auth_context),
):
    """List test runs for an assistant."""
    require_inspection(auth, assistant_id)
    svc = TestService()
    return svc.list_runs(assistant_id, limit=limit)


@router.get("/assistant/{assistant_id}/tests/runs/{run_id}")
async def get_run(
    assistant_id: int,
    run_id: str,
    auth: AuthContext = Depends(get_auth_context),
):
    """Get full test run details (input + output + snapshot)."""
    require_inspection(auth, assistant_id)
    svc = TestService()
    run = svc.get_run(run_id)
    if not run or run["assistant_id"] != assistant_id:
        raise HTTPException(status_code=404, detail="Test run not found")
    return run


# ------------------------------------------------------------------
# Evaluations
# ------------------------------------------------------------------

@router.post("/assistant/{assistant_id}/tests/runs/{run_id}/evaluate")
async def evaluate_run(
    assistant_id: int,
    run_id: str,
    request: Request,
    auth: AuthContext = Depends(get_auth_context),
):
    """Submit an evaluation for a test run.

    Body: {"verdict": "good|bad|mixed", "notes": "optional text"}
    """
    auth.require_assistant_access(assistant_id, level="owner")
    body = await read_object(request)
    text_fields(body, "verdict", "evaluator", "notes")
    if body.get("dimensions") is not None and not isinstance(body["dimensions"], dict):
        invalid("dimensions", "Use a JSON object for evaluation dimensions.")
    verdict = body.get("verdict", "").strip().lower()
    if body.get('evaluator', 'user') not in {'user', 'legatus'}:
        raise HTTPException(status_code=400, detail='Evaluator must be user or legatus')
    if verdict not in ("good", "bad", "mixed"):
        raise HTTPException(status_code=400, detail="Verdict must be 'good', 'bad', or 'mixed'")

    svc = TestService()
    run = svc.get_run(run_id)
    if not run or run["assistant_id"] != assistant_id:
        raise HTTPException(status_code=404, detail="Test run not found")

    result = svc.create_evaluation(
        test_run_id=run_id,
        evaluator="legatus" if body.get('evaluator') == 'legatus' else "user",
        verdict=verdict,
        notes=body.get("notes", ""),
        dimensions=body.get("dimensions"),
    )
    return result


@router.get("/assistant/{assistant_id}/tests/evaluations")
async def list_evaluations(
    assistant_id: int,
    auth: AuthContext = Depends(get_auth_context),
):
    """List all evaluations for an assistant's test runs."""
    require_inspection(auth, assistant_id)
    svc = TestService()
    return svc.list_evaluations(assistant_id)
