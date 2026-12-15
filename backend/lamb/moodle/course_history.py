"""Identify a verified existing upload before delivering an approved course selection."""
from lamb.aac.liteshell.http_client import APIResponseError
from .document_sources import digest
from .imports import import_identity
from .transfer_evidence import job_id, matches
from .workload import require_destination


class UnverifiedPriorImport(ValueError):
    """The same material may be in the destination. Do not start another upload."""


def fingerprint(data):
    """Same Moodle author, location, original, converted representation and chunking."""
    destination = data["destination"]
    if destination.get("single_file") or not destination.get("kb_id"):
        return None
    source = data["source"]
    review = data["review"]
    if not review.get("source_hash") or not review.get("converted_hash") or not review.get("ingestion"):
        return None
    return digest([import_identity(data["binding"]), str(destination["kb_id"]),
                   source["kind"], source["course_id"], source["module_id"],
                   source.get("item_id"), source["source_path"], review["source_hash"],
                   review["converted_hash"], review["ingestion"]])


def saved_match(data, import_id, registry_id):
    """Pin the approved result even if the original receipt is refreshed later."""
    return {"import_id": import_id, "file_registry_id": registry_id,
            "proof": digest([data["review"]["review_id"], fingerprint(data), import_id, registry_id])}


class CourseHistory:
    """One bounded cache per batch. Only file stamps and digests survive between items."""

    def __init__(self):
        self.cache = {}

    def candidates(self, store, data):
        # The private directory is scoped to the current Creator and organization.
        # Each delivery holds its normal owner lock. Look again for intervening
        # writes after that lock has been released between documents.
        wanted = fingerprint(data)
        if wanted is None:
            return
        for key in store.receipt_ids():
            path = store.path("receipts", key)
            st = path.stat()
            stamp = (st.st_ino, st.st_mtime_ns, st.st_size)
            saved, value = self.cache.get(key, (None, None))
            record = None
            if stamp != saved:
                record = store.get("receipts", key)
                if not isinstance(record, dict) or record.get("import_id") != key:
                    raise UnverifiedPriorImport("Invalid receipt identity")
                value = fingerprint(record)
                self.cache[key] = (stamp, value)
            if value == wanted:
                yield record or store.get("receipts", key)

    async def find(self, store, data, http, runtime):
        kid = data["destination"]["kb_id"]
        uncertain = False
        for record in self.candidates(store, data):
            if record["status"] == "failed":
                continue
            if record["status"] != "completed" or record.get("needs_evidence"):
                uncertain = True
                continue
            key = record["result"].get("file_registry_id")
            if not str(key).isdecimal() or int(key) < 1:
                uncertain = True
                continue
            missing = False
            try:
                job = await http.get(f"/creator/knowledgebases/kb/{kid}/ingestion-jobs/{key}")
            except APIResponseError as error:
                if error.status_code != 404:
                    raise
                missing = True
            if runtime.result_binding() != data["binding"]:
                raise PermissionError("Moodle connection changed while verifying a prior import")
            require_destination(runtime, data["destination"])
            if missing:
                continue
            if str(job_id(job)) != str(key) or str(job.get("collection_id")) != str(kid):
                uncertain = True
                continue
            if job.get("status") == "deleted":
                continue
            if job.get("status") == "completed" and matches(record, job):
                return saved_match(data, record["import_id"], key)
            uncertain = True
        if uncertain:
            raise UnverifiedPriorImport("Inspect the existing upload before importing this file again")
        return None
