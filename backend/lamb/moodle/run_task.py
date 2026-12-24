"""Chart, news and evidence reads for a verified connection."""


def run_task(runtime, key, params, *, cancel, progress, full):
    from .runtime import MoodleHTTPClient, MoodleScope, TokenCipher

    if key in {"chart.list", "chart.read"}:
        from .charts import ChartStore

        charts = ChartStore(runtime)
        if key == "chart.read" and charts.is_deleted(params["chart_id"]):
            return charts.read(params["chart_id"])
        binding = runtime.result_binding()
        if key == "chart.list":
            data = charts.listing(params.get("offset", 0))
        else:
            data = charts.read(params["chart_id"])
            if data.get("status") == "deleted":
                return data
            data = dict(data, evidence_kind="saved_snapshot", refreshed=False)
        if runtime.result_binding() != binding:
            raise PermissionError("Moodle connection changed; snapshot withheld")
        return data
    from .forum_activity import GuardedClient
    from .runs import RunStore
    from .results import ResultStore, evidence_page

    snap = runtime.snapshot()
    record = snap["record"]

    def revalidate():
        current = runtime.snapshot()
        if (
            current["generation"] != snap["generation"]
            or current["policy"] != snap["policy"]
        ):
            raise PermissionError(
                "Moodle connection changed during this task; result withheld"
            )

    token = (runtime._cipher or TokenCipher()).decrypt(
        record["token_encrypted"],
        organization_id=runtime.store.organization_id,
        owner_id=runtime.store.owner_id,
        base_url=record["base_url"],
    )
    results = ResultStore(
        runtime.store.organization_id,
        runtime.store.owner_id,
        base_url=record["base_url"],
        moodle_user_id=record["moodle_user_id"],
        generation=snap["generation"],
        root=runtime.cache_root,
    )
    with MoodleHTTPClient(
        record["base_url"],
        token,
        functions=record.get("functions"),
        readonly=True,
        timeout=15,
    ) as raw:
        client = GuardedClient(raw, revalidate=revalidate, cancel=cancel)
        if key == "chart.submissions":
            from .charts import chart_task

            return chart_task(
                runtime, client, record["moodle_user_id"], params, progress=progress
            )

        def record_targets(rows):
            from .forum_targets import remember_evidence

            if runtime.context.get("generation") != snap["generation"]:
                runtime.context.clear()
                runtime.context["generation"] = snap["generation"]
            remember_evidence(runtime.context, rows)

        if key in {"news", "continue"}:
            result = RunStore(results).execute(
                client,
                record["moodle_user_id"],
                params=params if key == "news" else None,
                result_id=params.get("result_id") if key == "continue" else None,
                progress=progress,
            )
            record_targets(result.get("post_preview", []))
            return result
        if key == "runs":
            client.checkpoint()
            return RunStore(results).listing()
        if key == "evidence":
            identity = params["result_id"]
            snapshot = results.read(identity)
            if snapshot.get("kind") == "document_read":
                raise ValueError(
                    "That is a document read; use moodle read summary, ask or verbatim"
                )
            # Fresh instructor verification before releasing previously stored
            # content, including after roles change without reconnecting.
            from .forum_traversal import require_retained_access

            require_retained_access(
                MoodleScope(client, record["moodle_user_id"]), snapshot
            )
            client.checkpoint()
            if full:
                from .forum_activity import preview

                # Keep original HTML only in private storage. The viewer uses
                # plain text and never parses source HTML (even in an inert DOM).
                snapshot["posts"] = [
                    {
                        **{k: v for k, v in p.items() if k != "source"},
                        "subject_text": preview(p["source"].get("subject", ""), 1000)[
                            0
                        ],
                        "message_text": preview(
                            p["source"].get("message", ""), 2 * 1024 * 1024
                        )[0],
                    }
                    for p in snapshot["posts"]
                ]
                return {
                    "result_id": identity,
                    "snapshot": snapshot,
                    "base_url": record["base_url"],
                }
            result = evidence_page(identity, snapshot, params.get("offset", 0))
            record_targets(result["items"])
            return result
    raise ValueError("Unknown Moodle task")
