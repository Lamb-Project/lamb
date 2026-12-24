"""Document inventory, delivery and reconciliation with a read-only Moodle client."""


def run_document(
    runtime, client, snap, record, token, key, params, *, cancel, confirmed, review
):
    from .runtime import MoodleScope

    if key.startswith("folder."):
        from .folders import listing, inventory
        from .batch_status import load_batch, status

        if key == "folder.list":
            result = listing(client, record, runtime.context, params["course_id"])
        elif key == "folder.inspect":
            result = inventory(runtime, client, record, params)[0]
        else:
            ticket = load_batch(runtime, params["batch_id"])
            MoodleScope(client, record["moodle_user_id"]).require_teacher(
                ticket["review"]["source"]["course_id"]
            )
            current_status = status(runtime, ticket)
            if key == "folder.stop":
                from .batch_worker import request_stop

                result = request_stop(runtime, ticket)
            elif key == "folder.reconcile":
                from .reconciliation import Reconcile

                result = Reconcile(runtime.result_binding(), params["batch_id"])
            elif key == "folder.status" or (
                key == "folder.finish" and not current_status["can_continue"]
            ):
                result = current_status
            else:
                from .batch_resume import prepare_remaining

                result = prepare_remaining(
                    runtime, client, record, token, ticket, retry=key == "folder.retry"
                )
    elif key in {"page.list", "book.list"}:
        from .document_sources import list_activities

        result = list_activities(
            client,
            key.split(".")[0],
            params["course_id"],
            record["moodle_user_id"],
            record["base_url"],
            runtime.context,
        )
    elif key.startswith("read.") or key.endswith(".read"):
        from .reading import read_source, followup, check_cancelled

        check_cancelled(cancel)
        from .results import ResultStore

        if not runtime.owner_email:
            raise PermissionError("Reading needs the signed-in LAMB user")
        results = ResultStore(
            runtime.store.organization_id,
            runtime.store.owner_id,
            base_url=record["base_url"],
            moodle_user_id=record["moodle_user_id"],
            generation=snap["generation"],
            root=runtime.cache_root,
        )
        if key.endswith(".read"):
            result = read_source(
                runtime,
                client,
                record,
                token,
                key,
                params,
                results,
                runtime.owner_email,
                cancel=cancel,
            )
        else:
            result = followup(
                runtime,
                client,
                record,
                key,
                params,
                results,
                runtime.owner_email,
                cancel=cancel,
            )
        check_cancelled(cancel)
    elif key == "import.list":
        from .imports import visible_receipts

        result = visible_receipts(
            runtime, MoodleScope(client, record["moodle_user_id"])
        )
    elif key == "import.check":
        from .imports import check

        result = check(runtime, client, record, token, params)
    elif key in {"import.finish", "import.reconcile", "import.status"}:
        from .imports import (
            ResumeImport,
            load_receipt,
            public_receipt,
            store_for_runtime,
        )
        from .reconciliation import Reconcile
        from .workload import require_destination

        receipt = load_receipt(runtime, params["import_id"])
        MoodleScope(client, record["moodle_user_id"]).require_teacher(
            receipt["source"]["course_id"]
        )
        result = public_receipt(receipt)
        if key == "import.reconcile" and result["outcome"] == "reconciliation_needed":
            result = Reconcile(
                runtime.result_binding(),
                import_id=params["import_id"],
                job_id=params.get("job_id"),
            )
        elif key == "import.finish" and result["can_continue"]:
            if confirmed is not True:
                raise PermissionError("Finishing a replacement requires approval")
            require_destination(runtime, receipt["destination"])
            result = ResumeImport(receipt, store_for_runtime(runtime))
    else:
        from .imports import confirm

        if confirmed is not True:
            raise PermissionError(
                "Importing a Moodle document requires explicit confirmation"
            )
        result = confirm(runtime, client, record, token, key, params, review)
    return result
