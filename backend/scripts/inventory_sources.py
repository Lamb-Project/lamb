"""List what an installation holds before its documents, Knowledge Bases and assistants move to 1.0.

Run it on a stopped copy, normally one made by snapshot_student_chat.py. It writes
nothing to the copy, starts no service and calls no model:

    python scripts/inventory_sources.py /recovery/snapshot --output /private/inventory.json

Every object is listed once, as ready or with the reasons why a person must look
at it. The report holds counts, IDs and digests. It leaves out names, email
addresses, course text, addresses and credentials. IDs still point at real people
and courses, so keep the report with the backup.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import nullcontext
from hashlib import sha256
from html import unescape
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from urllib.parse import unquote, urlsplit

if __package__:
    from .snapshot_student_chat import NATIVE_STORES, checksum, offline_source, store_entries, verify
else:
    from snapshot_student_chat import NATIVE_STORES, checksum, offline_source, store_entries, verify

VERSION = 1
KB_ADDRESSES = ("http://kb:9090", "http://localhost:9090", "http://127.0.0.1:9090")
KB_IMPORTERS = {"simple_ingest", "markitdown_ingest", "markitdown_plus_ingest", "markitdown_hierarchical_ingest",
                "hierarchical_ingest", "url_ingest", "youtube_transcript_ingest"}
RETRIEVAL = {"": "none", "no_rag": "none", "simple_rag": "search", "context_aware_rag": "search",
             "hierarchical_rag": "search", "single_file_rag": "file", "rubric_rag": "rubric"}
CONNECTORS = {"", "openai", "ollama", "bypass"}
MEDIA = re.compile(r"/static/public/(\d+)/([^\s\"'<>()\[\]{}\\]+)")
# As file_edits.py of the KB server writes it on each passage.
PASSAGE_TAG = "lamb_registry_key"
# What else hangs from an assistant. Counted, so that a later comparison can prove nothing was lost.
RELATED = ("assistant_publish", "assistant_shares", "assistant_test_scenarios", "assistant_test_runs",
           "lti_activity_assistants", "conversations", "lamb_chats", "lti_activities", "creator_teams",
           "team_members", "rubrics", "prompt_templates", "notepads")


def parsed(value, kind=dict):
    try:
        result = json.loads(value) if isinstance(value, (str, bytes)) else value
    except ValueError:
        return None
    return result if isinstance(result, kind) else None


def address(url):
    """Compare two addresses of a server. An unreadable one matches nothing."""
    try:
        parts = urlsplit(str(url).strip())
        port = parts.port or {"http": 80, "https": 443}.get(parts.scheme)
        return parts.scheme, (parts.hostname or "").lower(), port, parts.path.rstrip("/")
    except ValueError:
        return None


def words(text):
    return re.findall(r"\w+", text)


class Source:
    """The text a file's passages were cut from, to notice passages edited since."""

    def __init__(self, path):
        text = path.read_text(encoding="utf-8", errors="replace")
        # Most importers left the passages they cut in a JSON file beside the original.
        cuts = parsed(text, list) if path.suffix.lower() == ".json" else None
        self.cuts = {cut.get("text") for cut in cuts if isinstance(cut, dict)} if cuts else None
        self.exact = path.suffix.lower() != ".html"
        listed = words(text if self.exact else unescape(text))
        self.text, self.known = " " + " ".join(listed) + " ", set(listed)

    def holds(self, passage):
        if self.cuts is not None:
            return passage in self.cuts
        # A cut can fall inside a word, at either end. A preview has its own
        # markup, so there only words that it lacks count as a difference.
        inner = words(passage)[1:-1]
        return " " + " ".join(inner) + " " in self.text or (not self.exact and self.known.issuperset(inner))


class Table:
    """Read tables that may be absent, or lack columns, in an older installation."""

    def __init__(self, connection, prefix=""):
        self.c, self.prefix = connection, prefix
        connection.row_factory = sqlite3.Row
        self.names = {name.lower(): name for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}

    def has(self, name):
        return (self.prefix + name).lower() in self.names

    def rows(self, name, order="id"):
        if not self.has(name):
            return []
        table = self.names[(self.prefix + name).lower()]
        return [dict(row) for row in self.c.execute(f'SELECT * FROM "{table}" ORDER BY "{order}"')]

    def count(self, name):
        table = self.names[(self.prefix + name).lower()]
        return self.c.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]


class Inventory:
    def __init__(self, stores, *, prefix="LAMB_", kb_addresses=()):
        self.stores, self.prefix = stores, prefix
        self.kb_addresses = {address(url) for url in (*KB_ADDRESSES, *kb_addresses)}
        self.objects, self.related, self.schema = [], {}, {}
        self.origins = set()
        self.digests = {}

    def add(self, kind, key, reasons=(), **facts):
        self.objects.append({"kind": kind, "id": str(key), "state": "review" if reasons else "ready",
                             **({"reasons": sorted(set(reasons))} if reasons else {}),
                             **{name: value for name, value in facts.items() if value is not None}})

    def digest(self, path):
        if path not in self.digests:
            self.digests[path] = checksum(path)
        return self.digests[path]

    def files(self, store, folder=""):
        root = self.stores.get(store)
        root = root / folder if root else None
        if root is None or not root.is_dir():
            return {}
        return {path.relative_to(root).as_posix(): path for path in store_entries(root) if path.is_file()}

    def database(self, store, name, work):
        root = self.stores.get(store)
        path = root / name if root else None
        return offline_source(path, work) if path is not None and path.is_file() else None

    # --- LAMB's own records ---

    def lamb(self, table):
        self.schema["lamb_migrations"] = [row["version"] for row in table.rows("schema_version", "version")]
        self.organizations = {row["id"]: parsed(row.get("config")) or {} for row in table.rows("organizations")}
        creators = table.rows("Creator_users")
        self.creators = {row["id"]: row for row in creators}
        self.by_email = {(row["user_email"] or "").lower(): row["id"] for row in creators}
        registry = {str(row["kb_id"]): row for row in table.rows("kb_registry")}
        # The new Knowledge Bases live inside LAMB, so they have nothing to move.
        self.inside = {key: row for key, row in registry.items() if row.get("engine") == "lamb"}
        self.registry = {key: row for key, row in registry.items() if key not in self.inside}
        self.libraries = {row["id"]: row for row in table.rows("libraries")}
        self.library_items = {row["id"]: row for row in table.rows("library_items")}
        self.rubrics = {row["rubric_id"] for row in table.rows("rubrics")}
        self.published = {row["assistant_id"] for row in table.rows("assistant_publish", "assistant_id")}
        self.activities = Counter(row["assistant_id"] for row in table.rows("lti_activity_assistants"))
        self.assistants = table.rows("assistants")
        self.related = {name: table.count(name) for name in RELATED if table.has(name)}

    def workspace(self, creator_id, organization_id=None):
        """Who owns it, and what is wrong with that."""
        creator = self.creators.get(creator_id)
        if creator is None:
            return {"organization": organization_id}, ["owner_missing"]
        reasons = []
        if organization_id is not None and creator["organization_id"] != organization_id:
            reasons.append("owner_in_another_organization")
        organization = organization_id if organization_id is not None else creator["organization_id"]
        if organization not in self.organizations:
            reasons.append("organization_missing")
        return {"organization": organization, "owner": creator_id,
                "team": True if creator.get("auth_provider") == "team" else None}, reasons

    def own_kb_server(self, organization_id):
        """An organization can use a KB server of its own. Its collections are not in this copy."""
        config = self.organizations.get(organization_id, {})
        current = config.get("kb_server") or {}
        setup = ((config.get("setups") or {}).get("default") or {}).get("knowledge_base") or {}
        url = next((source[key] for source in (current, setup) for key in ("url", "server_url") if source.get(key)), None)
        return bool(url) and address(url) not in self.kb_addresses

    # --- Knowledge Bases ---

    def knowledge(self, kb, vectors):
        collections = {str(row["id"]): row for row in kb.rows("collections")} if kb else {}
        registered = defaultdict(list)
        for row in kb.rows("file_registry") if kb else ():
            registered[str(row["collection_id"])].append(row)
        self.schema["kb_tables"] = sorted(kb.names) if kb else []
        replacing = {str(row["collection_id"]) for row in kb.rows("file_replacements", "collection_id")} if kb else set()
        stored = self.files("kb-static")
        claimed = set()
        passages = self.passages(vectors)
        self.kb_ids = set(collections)

        for key, row in sorted(collections.items(), key=lambda pair: int(pair[0])):
            entry = self.registry.get(key)
            owner = str(row["owner"])
            place, reasons = self.workspace(
                entry["owner_user_id"] if entry else int(owner) if owner.isdigit() else None,
                entry["organization_id"] if entry else None)
            if entry is None:
                reasons.append("not_registered_in_lamb")
            else:
                if str(entry["owner_user_id"]) != owner:
                    reasons.append("owners_differ")
                if self.own_kb_server(entry["organization_id"]):
                    # The same number can exist on both servers.
                    reasons.append("organization_uses_another_kb_server")
            uuid = row.get("chromadb_uuid")
            found = passages.pop(uuid, None)
            if found is None:
                reasons.append("no_vector_collection")
                found = []
            if key in replacing:
                reasons.append("replacement_unfinished")
            matched = self.match(registered[key], found)
            loose = [passage for passage in found if passage["id"] not in matched["passages"]]
            if loose:
                reasons.append("passages_without_a_file")
            if any(not passage["text"] for passage in found):
                reasons.append("passages_without_text")
            self.add("knowledge_base", key, reasons, **place, shared=bool(entry["is_shared"]) if entry else None,
                     files=len(registered[key]), passages=len(found), unmatched_passages=len(loose))
            for file in registered[key]:
                self.kb_file(file, place, stored, claimed, matched, vectors)

        for key, entry in sorted(self.registry.items()):
            if key not in collections:
                place, reasons = self.workspace(entry["owner_user_id"], entry["organization_id"])
                reasons.append("on_another_kb_server" if self.own_kb_server(entry["organization_id"])
                               else "missing_from_kb_server")
                self.add("knowledge_base", key, reasons, **place, shared=bool(entry["is_shared"]))
        for key, entry in sorted(self.inside.items()):
            place, reasons = self.workspace(entry["owner_user_id"], entry["organization_id"])
            self.add("new_knowledge_base", key, reasons, **place, shared=bool(entry["is_shared"]))
        for key, rows in sorted(registered.items()):
            if key not in collections:
                for file in rows:
                    self.add("kb_file", file["id"], ["knowledge_base_missing"])
        for uuid, found in sorted(passages.items()):
            self.add("vector_collection", uuid, ["not_in_kb_server"], passages=len(found))
        for name in sorted(set(stored) - claimed):
            self.unclaimed("kb-static", name, stored[name])

    def unclaimed(self, store, name, path):
        # The path can hold a person's or a course's name.
        self.add("unclaimed_file", sha256(f"{store}/{name}".encode()).hexdigest()[:16], ["no_record"],
                 store=store, bytes=path.stat().st_size, sha256=self.digest(path))

    @staticmethod
    def passages(vectors):
        """Passages of each vector collection, read straight from Chroma's own SQLite file."""
        result = {}
        if vectors is None:
            return result
        result = {row["id"]: {} for row in vectors.rows("collections")}
        for collection, key in vectors.c.execute("""SELECT s.collection, e.id FROM embeddings e
                JOIN segments s ON s.id=e.segment_id ORDER BY e.id"""):
            result.setdefault(collection, {})[key] = {"id": key, "text": False, "names": {}}
        by_id = {key: passage for group in result.values() for key, passage in group.items()}
        wanted = ("chroma:document", PASSAGE_TAG, "source", "path", "filename", "file_url", "original_file_url",
                  "source_url")
        for key, name, value in vectors.c.execute(
                f"""SELECT id, key, CASE WHEN key='chroma:document' THEN length(string_value) ELSE string_value END
                    FROM embedding_metadata WHERE key IN ({','.join('?' * len(wanted))})""", wanted):
            if key not in by_id:
                continue
            if name == "chroma:document":
                by_id[key]["text"] = bool(value)
            elif value:
                by_id[key]["names"][name] = value
        return {collection: list(group.values()) for collection, group in result.items()}

    @staticmethod
    def match(files, passages):
        """Give each passage to its file. One that fits two files goes to neither."""
        tags, exact, names = {}, defaultdict(set), defaultdict(set)
        for file in files:
            path = Path(file["file_path"] or "")
            identity = json.dumps([file["collection_id"], file["id"], path.name])
            tags[sha256(identity.encode()).hexdigest()] = file["id"]
            for value in (file["file_path"], file["file_url"]):
                if value:
                    exact[value].add(file["id"])
            if file["plugin_name"] == "url_ingest":
                for url in (parsed(file["plugin_params"]) or {}).get("urls") or []:
                    exact[url].add(file["id"])
            # A converter names its preview after the server's own random name.
            if re.fullmatch(r"[a-fA-F0-9]{32}", path.stem):
                for name in {path.name, path.stem + ".html", path.stem + ".md"}:
                    names[name].add(file["id"])
        groups, matched, ambiguous = defaultdict(list), set(), set()
        for passage in passages:
            values = passage["names"]
            if PASSAGE_TAG in values:
                found = {tags[values[PASSAGE_TAG]]} if values[PASSAGE_TAG] in tags else set()
            else:
                found = set()
                for value in values.values():
                    found |= exact.get(value, set())
                    try:
                        found |= names.get(Path(unquote(urlsplit(value).path)).name, set())
                    except ValueError:
                        continue
            if len(found) == 1:
                groups[found.pop()].append(passage["id"])
                matched.add(passage["id"])
            elif found:
                ambiguous |= found
        return {"files": groups, "passages": matched, "ambiguous": ambiguous}

    @staticmethod
    def edited(vectors, passages, source):
        """How many passages hold text that their source does not."""
        count = 0
        for key in passages:
            row = vectors.c.execute("SELECT string_value FROM embedding_metadata WHERE id=? AND key='chroma:document'",
                                    (key,)).fetchone()
            count += bool(row and row[0]) and not source.holds(row[0])
        return count

    def kb_file(self, file, place, stored, claimed, matched, vectors):
        reasons, status = [], str(file["status"]).lower()
        found = matched["files"].get(file["id"], [])
        passages, preview, edited = len(found), None, None
        remote = file["plugin_name"] in ("url_ingest", "youtube_transcript_ingest")
        path = (file["file_path"] or "").replace("\\", "/")
        # The part below the server's static folder, wherever that was installed.
        tails = [path[found.end():] for found in re.finditer(r"/static/", path)]
        name = next((tail for tail in tails if tail in stored), None)
        source = stored.get(name)
        if file["plugin_name"] == "markitdown_ingest" and source is not None and source.suffix.lower() == ".html":
            # That importer saved its preview under the name of the uploaded page.
            reasons.append("original_replaced_by_preview")
        if file["file_url"]:
            self.origins.add((address(file["file_url"]) or ())[:3])
        if source is not None:
            claimed.add(name)
            stem = str(Path(name).with_suffix(""))
            # Previews and pictures the converter left beside the original.
            claimed |= {other for other in stored if other.startswith((stem + ".", stem + "/", stem + "_"))}
            preview = next((stored[stem + end] for end in (".md", ".html")
                            if stem + end in stored and stem + end != name), None)
            cuts = (stored.get(name + end) for end in (".json", ".hierarchical.json"))
            readable = next(filter(None, cuts), None) or preview or (
                source if source.suffix.lower() in (".txt", ".md", ".html") else None)
            if readable is not None:
                edited = self.edited(vectors, found, Source(readable))
                if edited:
                    reasons.append("passages_edited")
        elif status != "deleted" and not remote:
            reasons.append("original_missing")
        if source is not None and file["file_size"] and source.stat().st_size != file["file_size"] and not remote:
            reasons.append("original_changed")
        if status in ("pending", "processing"):
            reasons.append("import_unfinished")
        elif status in ("failed", "cancelled"):
            reasons.append("import_" + status)
        elif status == "deleted":
            if passages:
                reasons.append("deleted_with_passages")
        elif status != "completed":
            reasons.append("status_unknown")
        elif passages != (file["document_count"] or 0):
            reasons.append("passage_count_differs")
        if file["id"] in matched["ambiguous"]:
            reasons.append("passages_fit_two_files")
        if file["plugin_name"] not in KB_IMPORTERS:
            reasons.append("custom_importer")
        self.add("kb_file", file["id"], reasons, **place, knowledge_base=str(file["collection_id"]),
                 status=status, passages=passages, expected_passages=file["document_count"],
                 edited_passages=edited, sha256=self.digest(source) if source is not None else None,
                 preview_sha256=self.digest(preview) if preview is not None else None)

    # --- Libraries ---

    def library(self, table):
        items = {row["id"]: row for row in table.rows("content_items")} if table else {}
        libraries = {row["id"] for row in table.rows("libraries")} if table else set()
        self.schema["library_revision"] = [
            row["version_num"] for row in table.rows("alembic_version", "version_num")] if table else []
        stored = self.files("library-manager-data", "content")
        folders = defaultdict(dict)
        for name, path in stored.items():
            parts = name.split("/")
            folders["/".join(parts[:3])]["/".join(parts[3:])] = path
        for key, row in sorted(self.libraries.items()):
            place, reasons = self.workspace(row["owner_user_id"], row["organization_id"])
            if key not in libraries:
                reasons.append("missing_from_library_store")
            self.add("library", key, reasons, **place, shared=bool(row["is_shared"]))
        for key in sorted(libraries - set(self.libraries)):
            self.add("library", key, ["not_registered_in_lamb"])
        for key in sorted(set(items) | set(self.library_items)):
            item, mirror = items.get(key), self.library_items.get(key)
            if item is None:
                self.add("library_item", key, ["missing_from_library_store"], library=mirror["library_id"])
                continue
            reasons = []
            if mirror is None:
                reasons.append("not_registered_in_lamb")
            elif mirror["library_id"] != item["library_id"]:
                reasons.append("libraries_differ")
            content = folders.pop(f"{item['organization_id']}/{item['library_id']}/{key}", {})
            originals = [path for name, path in content.items() if name.startswith("original/")]
            if item["status"] == "failed":
                reasons.append("import_failed")
            elif item["status"] != "ready":
                reasons.append("import_unfinished")
            else:
                if "content/full.md" not in content:
                    reasons.append("text_missing")
                if item["source_type"] == "file" and len(originals) != 1:
                    reasons.append("original_missing")
            self.add("library_item", key, reasons, library=item["library_id"], status=item["status"],
                     sha256=self.digest(originals[0]) if len(originals) == 1 else None)
        for folder, content in sorted(folders.items()):
            self.add("library_folder", sha256(folder.encode()).hexdigest()[:16], ["no_record"], files=len(content))

    # --- Files of a Creator, and the assistants that use them ---

    def creator_files(self):
        self.references = {}
        for store, folder in (("lamb-static", "public"), ("lamb", "creator_sources")):
            for name, path in self.files(store, folder).items():
                parts = name.split("/")
                if len(parts) < 2 or not parts[0].isdigit():
                    if store == "lamb" or parts[0].startswith("."):
                        self.unclaimed(store, name, path)
                    continue  # Pictures and pages that come with LAMB.
                if store == "lamb":
                    # creator_sources/{owner}/{name}/{name}, with its extracted text beside it.
                    if len(parts) != 3 or parts[1] != parts[2]:
                        continue
                    self.references[f"{parts[0]}/sources/{parts[1]}"] = path
                else:
                    self.references[name] = path
        self.used = Counter()

    def assistant(self, row):
        owner = self.by_email.get((row["owner"] or "").lower())
        place, reasons = self.workspace(owner, row["organization_id"])
        settings = parsed(row.get("api_callback") or "{}")
        if settings is None:
            reasons.append("settings_unreadable")
            settings = {}
        processor = settings.get("rag_processor") or ""
        retrieval = RETRIEVAL.get(processor, "custom")
        if retrieval == "custom":
            reasons.append("custom_retrieval")
        if (settings.get("prompt_processor") or "simple_augment") != "simple_augment":
            reasons.append("custom_prompt_processor")
        if (settings.get("connector") or "") not in CONNECTORS:
            reasons.append("custom_connector")
        if any((row.get(name) or "").strip() for name in
               ("pre_retrieval_endpoint", "post_retrieval_endpoint", "RAG_endpoint")):
            reasons.append("external_hook")

        sources = [value.strip() for value in (row.get("RAG_collections") or "").split(",") if value.strip()]
        if retrieval == "search":
            if not sources:
                reasons.append("no_knowledge_base_chosen")
            if any(key not in self.kb_ids and key not in self.inside for key in sources):
                reasons.append("knowledge_base_missing")
        elif retrieval == "file":
            reference = settings.get("file_path")
            reference = str(reference or "")
            if reference and "/" not in reference and owner is not None:
                reference = f"{owner}/{reference}"  # As the first versions stored it.
            if reference not in self.references:
                reasons.append("file_missing")
            elif reference.split("/")[0] != str(owner):
                reasons.append("file_of_another_creator")
            else:
                self.used[reference] += 1
        elif retrieval == "rubric" and settings.get("rubric_id") not in self.rubrics:
            reasons.append("rubric_missing")
        template = row.get("prompt_template") or ""
        if retrieval in ("search", "file") and "{context}" not in template:  # A rubric goes in the system prompt.
            reasons.append("context_missing_from_template")
        elif retrieval in ("search", "file", "rubric") and template.count("{context}") > 1:
            reasons.append("context_repeated_in_template")
        # A picture or page linked from the text of the assistant.
        text = "\n".join([json.dumps(settings, ensure_ascii=False), row.get("description") or "",
                          row.get("system_prompt") or "", template])
        links = {f"{who}/{unquote(name).rstrip('.,;:!')}" for who, name in MEDIA.findall(text)}
        for link in links:
            self.used[link] += link in self.references
        if any(link not in self.references for link in links):
            reasons.append("linked_file_missing")
        self.add("assistant", row["id"], reasons, **place, retrieval=retrieval, processor=processor or None
                 if retrieval != "custom" else None, sources=sorted(sources) if retrieval == "search" else None,
                 published=row["id"] in self.published, activities=self.activities[row["id"]],
                 enabled=bool(row.get("enabled", 1)))

    def finish_files(self):
        for name, path in sorted(self.references.items()):
            place, reasons = self.workspace(int(name.split("/")[0]))
            self.add("creator_file", sha256(name.encode()).hexdigest()[:16], reasons, **place,
                     assistants=+self.used[name], bytes=path.stat().st_size, sha256=self.digest(path))

    # --- The report ---

    def run(self):
        with tempfile.TemporaryDirectory(prefix="lamb-inventory-") as work:
            source = self.database("lamb", "lamb_v4.db", work)
            if source is None:
                raise ValueError("The copy has no LAMB database")
            with source as c:
                table = Table(c, self.prefix)
                if not table.has("assistants"):
                    found = [name[:-len("Creator_users")] or "''" for name in table.names.values()
                             if name.endswith("Creator_users")]
                    raise ValueError(f"No assistants under --prefix {self.prefix or repr('')}. "
                                     f"Prefixes in this copy: {', '.join(sorted(found)) or 'none'}")
                self.lamb(table)
            empty = nullcontext(None)
            with (self.database("kb-data", "lamb-kb-server.db", work) or empty) as kb, \
                 (self.database("kb-data", "chromadb/chroma.sqlite3", work) or empty) as vectors:
                self.knowledge(Table(kb) if kb else None, Table(vectors) if vectors else None)
            with (self.database("library-manager-data", "library-manager.db", work) or empty) as library:
                self.library(Table(library) if library else None)
            self.creator_files()
            for row in self.assistants:
                self.assistant(row)
            self.finish_files()
        return self.report()

    def report(self):
        self.objects.sort(key=lambda entry: (entry["kind"], entry["id"].zfill(12)))
        totals = defaultdict(Counter)
        reasons = defaultdict(Counter)
        for entry in self.objects:
            totals[entry["kind"]][entry["state"]] += 1
            for reason in entry.get("reasons", ()):
                reasons[entry["kind"]][reason] += 1
        return {
            "version": VERSION, "schema": self.schema,
            "missing_stores": sorted(name for name in NATIVE_STORES if name not in self.stores),
            "totals": {kind: dict(sorted(count.items())) for kind, count in sorted(totals.items())},
            "review": {kind: dict(sorted(count.items())) for kind, count in sorted(reasons.items())},
            "organizations": len(self.organizations), "creators": len(self.creators),
            "organizations_with_their_own_kb_server": sum(map(self.own_kb_server, self.organizations)),
            "addresses_in_kb_links": len(self.origins), "related_records": self.related, "objects": self.objects,
        }


def open_copy(root):
    """The stores of a verified snapshot, or of a folder that holds the stopped stores by name."""
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Choose the folder of a stopped copy")
    if (root / "manifest.json").exists():
        verify(root)
    return {name: root / name for name in NATIVE_STORES if (root / name).is_dir()}


def summary(report):
    lines = []
    for kind, count in report["totals"].items():
        lines.append(f"{kind.replace('_', ' ')}: {count.get('ready', 0)} ready, {count.get('review', 0)} to review")
        lines += [f"    {reason.replace('_', ' ')}: {n}" for reason, n in report["review"].get(kind, {}).items()]
    if report["missing_stores"]:
        lines.append("Not in this copy: " + ", ".join(report["missing_stores"]))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("copy", type=Path, help="Snapshot folder, or a folder with the stopped stores: "
                        + ", ".join(NATIVE_STORES))
    parser.add_argument("--output", type=Path, help="New file for the full report")
    parser.add_argument("--prefix", default=os.getenv("LAMB_DB_PREFIX", "LAMB_"),
                        help="LAMB_DB_PREFIX of the installation (default LAMB_)")
    parser.add_argument("--kb-address", action="append", default=[], metavar="URL",
                        help="Another address of the installation's own KB server. Repeat as needed")
    args = parser.parse_args(argv)
    try:
        root = args.copy.resolve()
        if args.output and root in args.output.resolve().parents:
            raise ValueError("Write the report outside the copy")
        report = Inventory(open_copy(args.copy), prefix=args.prefix, kb_addresses=args.kb_address).run()
        if args.output:
            with os.fdopen(os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
                json.dump(report, stream, indent=1, sort_keys=True)
                stream.write("\n")
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Inventory stopped: {error}", file=sys.stderr)
        return 1
    print(summary(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
