"""Assistant test scenarios, test runner, and evaluation service.

Provides CRUD for test scenarios, execution through the real completion
pipeline, and evaluation recording.
"""

from __future__ import annotations

import json
import time
import uuid
from copy import deepcopy
from datetime import datetime
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from lamb.auth_context import AuthContext

from lamb.database_manager import LambDatabaseManager
from lamb.logging_config import get_logger

logger = get_logger(__name__, component="TEST")


class ScenarioFailure(ValueError):
    """A safe, user-facing reason for a failed test. Never include a provider response."""

    def __init__(self, status_code: int, code: str | None = None, processor: str = "",
                 source: str | None = None):
        self.status_code = status_code
        if status_code == 422 and code == "required_source_unavailable":
            kind = "document" if source == "fixed_document" else {
                "single_file_rag": "file", "rubric_rag": "rubric"}.get(processor, "source")
            message = f"The required {kind} is unavailable or empty. Check the assistant settings."
        elif status_code == 429:
            message = "The assistant reached a quota or rate limit."
        elif status_code in (401, 403, 404):
            message = "This assistant is unavailable to the current user."
        else:
            message = "The test completion failed."
        super().__init__(message)


def run_summary(row: dict) -> dict:
    """Return the same fields for the original POST, its replay and the history list."""
    result = dict(row)
    result.pop("assistant_snapshot", None)
    if "output" in result:
        output = result.pop("output")
        choices = output.get("choices") if isinstance(output, dict) else None
        result["response"] = choices[0].get("message", {}).get("content", "") if choices else ""
    return result


class TestService:
    """Manage test scenarios, runs, and evaluations."""

    def __init__(self):
        self.db = LambDatabaseManager()
        self._prefix = self.db.table_prefix

    # ------------------------------------------------------------------
    # Scenarios
    # ------------------------------------------------------------------

    def create_scenario(
        self,
        assistant_id: int,
        title: str,
        messages: list[dict],
        created_by: str,
        description: str = "",
        scenario_type: str = "single_turn",
        expected_behavior: str = "",
        tags: list[str] | None = None,
    ) -> dict:
        scenario_id = str(uuid.uuid4())
        now = datetime.utcnow().isoformat()
        conn = self.db.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                f"""INSERT INTO {self._prefix}assistant_test_scenarios
                (id, assistant_id, title, description, scenario_type, messages,
                 expected_behavior, tags, created_by, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (scenario_id, assistant_id, title, description, scenario_type,
                 json.dumps(messages, ensure_ascii=False),
                 expected_behavior,
                 json.dumps(tags or [], ensure_ascii=False),
                 created_by, now, now),
            )
            conn.commit()
        finally:
            conn.close()
        return {"id": scenario_id, "title": title, "assistant_id": assistant_id}

    def list_scenarios(self, assistant_id: int) -> list[dict]:
        conn = self.db.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                f"""SELECT id, assistant_id, title, description, scenario_type,
                    messages, expected_behavior, tags, created_by, created_at, updated_at
                    FROM {self._prefix}assistant_test_scenarios
                    WHERE assistant_id = ? ORDER BY created_at""",
                (assistant_id,),
            )
            columns = [d[0] for d in cursor.description]
            rows = []
            for row in cursor.fetchall():
                d = dict(zip(columns, row))
                d["messages"] = json.loads(d.get("messages", "[]"))
                d["tags"] = json.loads(d.get("tags", "[]"))
                rows.append(d)
            return rows
        finally:
            conn.close()

    def get_scenario(self, scenario_id: str) -> Optional[dict]:
        conn = self.db.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                f"SELECT * FROM {self._prefix}assistant_test_scenarios WHERE id = ?",
                (scenario_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            columns = [d[0] for d in cursor.description]
            d = dict(zip(columns, row))
            d["messages"] = json.loads(d.get("messages", "[]"))
            d["tags"] = json.loads(d.get("tags", "[]"))
            return d
        finally:
            conn.close()

    def update_scenario(self, scenario_id: str, updates: dict) -> bool:
        allowed = {"title", "description", "scenario_type", "messages",
                   "expected_behavior", "tags"}
        fields = {k: v for k, v in updates.items() if k in allowed}
        if not fields:
            return False
        if "messages" in fields:
            fields["messages"] = json.dumps(fields["messages"], ensure_ascii=False)
        if "tags" in fields:
            fields["tags"] = json.dumps(fields["tags"], ensure_ascii=False)
        fields["updated_at"] = datetime.utcnow().isoformat()

        set_clause = ", ".join(f"{k} = ?" for k in fields)
        params = list(fields.values()) + [scenario_id]

        conn = self.db.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                f"UPDATE {self._prefix}assistant_test_scenarios SET {set_clause} WHERE id = ?",
                params,
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def delete_scenario(self, scenario_id: str) -> bool:
        conn = self.db.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                f"DELETE FROM {self._prefix}assistant_test_scenarios WHERE id = ?",
                (scenario_id,),
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Test runner
    # ------------------------------------------------------------------

    async def run_scenario(
        self,
        assistant_id: int,
        scenario_id: str | None,
        messages: list[dict],
        auth: AuthContext,
        debug_bypass: bool = False,
        request_id: str | None = None,
    ) -> dict:
        """Run a test completion through the real pipeline.

        Calls the completion endpoint internally with stream=False.
        Returns the test run record with response and token usage.
        """
        from fastapi import HTTPException
        from lamb import access_keys
        from lamb.completions.conversation_state import PromptContext
        from lamb.completions.main import run_lamb_assistant

        # A saved fixture is a fresh evaluation even if it includes several
        # turns. Keep the original inputs and never create a durable chat.
        snapshot = {}
        request = {
            "model": f"lamb_assistant.{assistant_id}",
            "messages": deepcopy(messages),
            "stream": False,
        }
        if debug_bypass:
            request["debug_bypass"] = True
        start_time = time.monotonic()
        try:
            response = await run_lamb_assistant(
                request, assistant_id, prompt_context=PromptContext(),
                key=access_keys.for_creator(self.db, auth), scenario_snapshot=snapshot,
            )
            output = json.loads(response.body)
        except HTTPException as exc:
            raise ScenarioFailure(exc.status_code) from exc
        except Exception as exc:
            logger.error("Test run failed for assistant %s (%s)", assistant_id, type(exc).__name__)
            raise ScenarioFailure(500) from exc

        elapsed_ms = (time.monotonic() - start_time) * 1000
        if not isinstance(output, dict):
            raise ScenarioFailure(502)
        if response.status_code >= 400 or "error" in output:
            error = output.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            raise ScenarioFailure(response.status_code if response.status_code >= 400 else 502,
                                  code, snapshot.get("rag_processor", ""),
                                  error.get("param") if isinstance(error, dict) else None)
        choices = output.get("choices")
        if not (isinstance(choices, list) and choices and isinstance(choices[0], dict)
                and isinstance(choices[0].get("message"), dict)):
            raise ScenarioFailure(502)
        token_usage = output.get("usage") or {}
        model_used = output.get("model") or snapshot.get("llm", "")

        # Save test run
        run_id = request_id or str(uuid.uuid4())
        now = datetime.utcnow().isoformat()
        conn = self.db.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                f"""INSERT INTO {self._prefix}assistant_test_runs
                (id, assistant_id, scenario_id, input_messages, output,
                 token_usage, assistant_snapshot, model_used, elapsed_ms, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, assistant_id, scenario_id,
                 json.dumps(messages, ensure_ascii=False),
                 json.dumps(output, default=str, ensure_ascii=False),
                 json.dumps(token_usage, ensure_ascii=False),
                 json.dumps(snapshot, ensure_ascii=False),
                 model_used, round(elapsed_ms, 1), now),
            )
            conn.commit()
        finally:
            conn.close()

        return run_summary({
            "id": run_id,
            "assistant_id": assistant_id,
            "scenario_id": scenario_id,
            "input_messages": messages,
            "output": output,
            "token_usage": token_usage,
            "model_used": model_used,
            "elapsed_ms": round(elapsed_ms, 1),
            "created_at": now,
        })

    async def run_all_scenarios(self, assistant_id: int, auth: AuthContext, debug_bypass: bool = False) -> list[dict]:
        """Run all scenarios for an assistant."""
        scenarios = self.list_scenarios(assistant_id)
        results = []
        for s in scenarios:
            try:
                result = await self.run_scenario(
                    assistant_id=assistant_id,
                    scenario_id=s["id"],
                    messages=s["messages"],
                    auth=auth,
                    debug_bypass=debug_bypass,
                )
                results.append(result)
            except Exception as e:
                results.append({
                    "scenario_id": s["id"],
                    "title": s["title"],
                    "error": str(e) if isinstance(e, ScenarioFailure) else "The test run failed.",
                })
        return results

    # ------------------------------------------------------------------
    # Test runs
    # ------------------------------------------------------------------

    def list_runs(self, assistant_id: int, limit: int = 50) -> list[dict]:
        conn = self.db.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                f"""SELECT id, assistant_id, scenario_id, input_messages, output,
                    token_usage, model_used, elapsed_ms, created_at
                    FROM {self._prefix}assistant_test_runs
                    WHERE assistant_id = ? ORDER BY created_at DESC LIMIT ?""",
                (assistant_id, limit),
            )
            columns = [d[0] for d in cursor.description]
            rows = []
            for row in cursor.fetchall():
                d = dict(zip(columns, row))
                d["input_messages"] = json.loads(d.get("input_messages", "[]"))
                d["token_usage"] = json.loads(d.get("token_usage", "{}"))
                d["output"] = json.loads(d.get("output", "{}"))
                rows.append(run_summary(d))
            return rows
        finally:
            conn.close()

    def get_run(self, run_id: str) -> Optional[dict]:
        conn = self.db.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                f"SELECT * FROM {self._prefix}assistant_test_runs WHERE id = ?",
                (run_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            columns = [d[0] for d in cursor.description]
            d = dict(zip(columns, row))
            d["input_messages"] = json.loads(d.get("input_messages", "[]"))
            d["output"] = json.loads(d.get("output", "{}"))
            d["token_usage"] = json.loads(d.get("token_usage", "{}"))
            d["assistant_snapshot"] = json.loads(d.get("assistant_snapshot", "{}"))
            return d
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Evaluations
    # ------------------------------------------------------------------

    def create_evaluation(
        self,
        test_run_id: str,
        evaluator: str,
        verdict: str,
        notes: str = "",
        dimensions: dict | None = None,
    ) -> dict:
        eval_id = str(uuid.uuid4())
        now = datetime.utcnow().isoformat()
        conn = self.db.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                f"""INSERT INTO {self._prefix}assistant_test_evaluations
                (id, test_run_id, evaluator, verdict, notes, dimensions, confirmed_by_user, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (eval_id, test_run_id, evaluator, verdict, notes,
                 json.dumps(dimensions, ensure_ascii=False) if dimensions else None,
                 True if evaluator == "user" else None,
                 now),
            )
            conn.commit()
        finally:
            conn.close()
        return {"id": eval_id, "test_run_id": test_run_id, "verdict": verdict}

    def list_evaluations(self, assistant_id: int) -> list[dict]:
        """List evaluations for all test runs of an assistant."""
        conn = self.db.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                f"""SELECT e.id, e.test_run_id, e.evaluator, e.verdict, e.notes,
                    e.confirmed_by_user, e.created_at, r.scenario_id, r.model_used
                    FROM {self._prefix}assistant_test_evaluations e
                    JOIN {self._prefix}assistant_test_runs r ON e.test_run_id = r.id
                    WHERE r.assistant_id = ?
                    ORDER BY e.created_at DESC""",
                (assistant_id,),
            )
            columns = [d[0] for d in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]
        finally:
            conn.close()
