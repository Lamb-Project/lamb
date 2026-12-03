"""Token usage, costs and assistant quotas.

Part of LambDatabaseManager (lamb.database_manager); see the package docstring.
"""
import json
import time
from lamb.logging_config import get_logger

# The logger of lamb.database_manager: records keep the name they had before the split.
logger = get_logger("lamb.database_manager", component="DB")


class UsageMixin:
    def log_token_usage(self, assistant_id: int, org_id: int, model_name: str, provider: str, usage_data: dict):
        """Write one row to usage_logs for a completed request.

        usage_data should contain: prompt_tokens, completion_tokens, total_tokens.
        Errors are caught and logged — never propagated to callers.
        """
        try:
            prompt_tokens = usage_data.get('prompt_tokens', 0)
            completion_tokens = usage_data.get('completion_tokens', 0)
            total_tokens = usage_data.get('total_tokens', 0)
            now = int(time.time())

            conn = self.get_connection()
            if not conn:
                return
            try:
                with conn:
                    conn.execute(
                        f"""INSERT INTO {self.table_prefix}usage_logs
                        (organization_id, assistant_id, usage_data, model_name, provider, created_at)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                    (org_id, assistant_id, json.dumps(usage_data), model_name, provider, now)
                )

                conn.execute(
                    f"""
                    INSERT INTO {self.table_prefix}assistant_usage_totals 
                    (assistant_id, prompt_tokens_total, completion_tokens_total, total_tokens_total, cost_usd_total, updated_at)
                    VALUES (
                        ?, 
                        ?, 
                        ?, 
                        ?, 
                        COALESCE((SELECT COALESCE(input_per_1m, 0) * ? / 1000000.0 + COALESCE(output_per_1m, 0) * ? / 1000000.0 
                         FROM {self.table_prefix}model_pricing 
                         WHERE provider = ? AND model_name = ?), 0.0),
                        ?
                    )
                    ON CONFLICT(assistant_id) DO UPDATE SET
                        prompt_tokens_total = prompt_tokens_total + excluded.prompt_tokens_total,
                        completion_tokens_total = completion_tokens_total + excluded.completion_tokens_total,
                        total_tokens_total = total_tokens_total + excluded.total_tokens_total,
                        cost_usd_total = cost_usd_total + COALESCE(excluded.cost_usd_total, 0),
                        updated_at = excluded.updated_at
                    """,
                    (
                        assistant_id, 
                        prompt_tokens, 
                        completion_tokens, 
                        total_tokens, 
                        prompt_tokens, completion_tokens, provider, model_name,
                        now
                    )
                )
                conn.commit()
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Failed to log token usage for assistant {assistant_id}: {e}")

    def check_assistant_quota(self, assistant_id: int) -> bool:
        """
        Check if the assistant is within its quota limit and isn't blocked.
        Returns True if they can continue, False if blocked or over hard limit.
        """
        try:
            conn = self.get_connection()
            if not conn:
                return True
            try:
                with conn:
                    cursor = conn.cursor()
                    cursor.execute(f"""
                        SELECT a.is_blocked, a.quota_limit_usd, u.cost_usd_total
                    FROM {self.table_prefix}assistant_quota_alerts a
                    LEFT JOIN {self.table_prefix}assistant_usage_totals u ON a.assistant_id = u.assistant_id
                    WHERE a.assistant_id = ?
                """, (assistant_id,))

                row = cursor.fetchone()
                if not row:
                    return True # No limits configured

                is_blocked, quota_limit_usd, cost_usd_total = row

                if is_blocked:
                    return False

                if quota_limit_usd is not None and cost_usd_total is not None:
                    if float(cost_usd_total) >= float(quota_limit_usd):
                        return False

                return True
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Error checking assistant quota for {assistant_id}: {e}")
            return True # Fail open to avoid blocking

    def get_assistant_cost_usd(self, assistant_id: int) -> float:
        """Return the total estimated cost in USD for all logged requests for this assistant.

        Returns 0.0 when there is no pricing data or no usage logged.
        Uses SQLite json_extract to pull token counts from the JSON blob.
        """
        query = f"""
            SELECT
              COALESCE(SUM(
                COALESCE(json_extract(ul.usage_data, '$.prompt_tokens'), 0)
                  * COALESCE(mp.input_per_1m, 0) / 1000000.0
                +
                COALESCE(json_extract(ul.usage_data, '$.completion_tokens'), 0)
                  * COALESCE(mp.output_per_1m, 0) / 1000000.0
              ), 0.0)
            FROM {self.table_prefix}usage_logs ul
            LEFT JOIN {self.table_prefix}model_pricing mp
                   ON ul.model_name = mp.model_name
                  AND ul.provider   = mp.provider
            WHERE ul.assistant_id = ?
        """
        try:
            connection = self.get_connection()
            if not connection:
                return 0.0
            try:
                cursor = connection.cursor()
                cursor.execute(query, (assistant_id,))
                row = cursor.fetchone()
                return float(row[0]) if row and row[0] is not None else 0.0
            finally:
                connection.close()
        except Exception as e:
            logger.error(f"Error computing cost for assistant {assistant_id}: {e}")
            return 0.0

    def get_assistant_token_usage(self, assistant_id: int) -> dict:
        """Return aggregate token counts for a single assistant.

        Returns a dict with prompt_tokens, completion_tokens, total_tokens (all int).
        Falls back to zeros on error or no data.
        """
        query = f"""
            SELECT
                COALESCE(SUM(json_extract(ul.usage_data, '$.prompt_tokens')), 0)     AS prompt_tokens,
                COALESCE(SUM(json_extract(ul.usage_data, '$.completion_tokens')), 0) AS completion_tokens,
                COALESCE(SUM(json_extract(ul.usage_data, '$.total_tokens')), 0)      AS total_tokens
            FROM {self.table_prefix}usage_logs ul
            WHERE ul.assistant_id = ?
        """
        try:
            connection = self.get_connection()
            if not connection:
                return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            try:
                cursor = connection.cursor()
                cursor.execute(query, (assistant_id,))
                row = cursor.fetchone()
                if row:
                    return {
                        "prompt_tokens": int(row[0] or 0),
                        "completion_tokens": int(row[1] or 0),
                        "total_tokens": int(row[2] or 0),
                    }
                return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            finally:
                connection.close()
        except Exception as e:
            logger.error(f"Error fetching token usage for assistant {assistant_id}: {e}")
            return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    def get_all_assistants_with_usage(self) -> list:
        """Return all assistants with aggregate token usage and estimated cost (admin view).

        Each row contains: id, name, owner, organization_name, api_callback,
        prompt_tokens, completion_tokens, total_tokens, cost_usd.
        Quota fields are derived from api_callback in the calling layer.
        """
        query = f"""
            SELECT
                a.id,
                a.name,
                a.owner,
                o.name  AS organization_name,
                a.api_callback,
                COALESCE(ut.prompt_tokens_total, 0) AS prompt_tokens,
                COALESCE(ut.completion_tokens_total, 0) AS completion_tokens,
                COALESCE(ut.total_tokens_total, 0) AS total_tokens,
                COALESCE(ut.cost_usd_total, 0.0) AS cost_usd,
                qa.thresholds_config
            FROM {self.table_prefix}assistants a
            LEFT JOIN {self.table_prefix}organizations o   ON a.organization_id = o.id
            LEFT JOIN {self.table_prefix}assistant_usage_totals ut ON ut.assistant_id = a.id
            LEFT JOIN {self.table_prefix}assistant_quota_alerts qa ON qa.assistant_id = a.id
            ORDER BY cost_usd DESC, a.id ASC
        """
        try:
            connection = self.get_connection()
            if not connection:
                return []
            try:
                cursor = connection.cursor()
                cursor.execute(query)
                rows = cursor.fetchall()
                results = []
                for row in rows:
                    results.append({
                        "id": row[0],
                        "name": row[1],
                        "owner": row[2],
                        "organization_name": row[3] or "",
                        "api_callback": row[4],
                        "prompt_tokens": int(row[5] or 0),
                        "completion_tokens": int(row[6] or 0),
                        "total_tokens": int(row[7] or 0),
                        "cost_usd": float(row[8] or 0.0),
                        "thresholds_config": row[9]
                    })
                return results
            finally:
                connection.close()
        except Exception as e:
            logger.error(f"Error fetching all assistants with usage: {e}")
            return []

    def update_assistant_quota(self, assistant_id: int, enabled: bool, cost_limit_usd, alert_thresholds=None) -> bool:
        """Patch only the quota key inside the assistant's api_callback JSON, and update the alerts table.

        Cost_limit_usd can be a float or None (unlimited).
        Leaves all other metadata fields untouched.
        Returns True on success.
        """
        try:
            conn = self.get_connection()
            if not conn:
                return False
            try:
                with conn:
                    cursor = conn.cursor()

                    # Update the assistant table JSON config
                cursor.execute(
                    f"SELECT api_callback FROM {self.table_prefix}assistants WHERE id = ?",
                    (assistant_id,)
                )
                row = cursor.fetchone()
                if row is None:
                    return False
                    
                import json
                try:
                    cb = json.loads(row[0]) if row[0] else {}
                except Exception:
                    cb = {}
                
                # Update quota dict inside metadata
                quota_dict = {"enabled": bool(enabled)}
                if enabled and cost_limit_usd is not None and str(cost_limit_usd).strip() != "":
                    try:
                        cost_limit_val = float(cost_limit_usd)
                        if cost_limit_val > 0:
                            quota_dict["cost_limit_usd"] = cost_limit_val
                    except ValueError:
                        pass
                cb['quota'] = quota_dict
                
                new_cb_json = json.dumps(cb)
                
                cursor.execute(
                    f"UPDATE {self.table_prefix}assistants SET api_callback = ?, updated_at = ? WHERE id = ?",
                    (new_cb_json, int(time.time()), assistant_id)
                )

                # Now update the assistant_quota_alerts table
                if enabled:
                    cost_limit_val = float(cost_limit_usd) if cost_limit_usd is not None and str(cost_limit_usd).strip() != "" else None
                    if cost_limit_val is not None and cost_limit_val <= 0:
                        cost_limit_val = None
                else:
                    cost_limit_val = None

                thresholds_json = json.dumps(alert_thresholds) if alert_thresholds else None

                cursor.execute(f"""
                    INSERT INTO {self.table_prefix}assistant_quota_alerts 
                    (assistant_id, quota_limit_usd, thresholds_config, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(assistant_id) DO UPDATE SET
                        quota_limit_usd = excluded.quota_limit_usd,
                        thresholds_config = excluded.thresholds_config,
                        updated_at = excluded.updated_at
                """, (assistant_id, cost_limit_val, thresholds_json, int(time.time())))
                
                conn.commit()
                return True
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Error updating quota for assistant {assistant_id}: {e}")
            return False
