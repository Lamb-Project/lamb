"""The inventory reads a stopped copy, finds what needs a person, and prints nothing private."""
from contextlib import closing
from hashlib import sha256
import json
import sqlite3

import pytest

from scripts import inventory_sources as inventory
from scripts.snapshot_student_chat import NATIVE_STORES, checksum, store_entries

PRIVATE = ("teacher@example.edu", "Photosynthesis", "leaf", "sk-secret", "private-school.example", "exam", "Biology")
A, B, C, D = (letter * 32 for letter in "abcd")
KB = "/opt/lamb/lamb-kb-server-stable/backend/static/"


def write(path, content=b""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())


def database(path, script, rows=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as c:
        c.executescript(script)
        for table, values in rows:
            c.execute(f"INSERT INTO {table} VALUES ({','.join('?' * len(values))})", values)
        c.commit()


def assistant(key, settings, *, owner="teacher@example.edu", sources="", template="{context} {user_input}", hook=""):
    return ("LAMB_assistants", (key, 1, f"Biology {key}", "", owner, json.dumps(settings), "", template, "", sources,
                                hook, "", 1))


@pytest.fixture
def school(tmp_path):
    root = tmp_path / "stores"
    for name in NATIVE_STORES:
        (root / name).mkdir(parents=True)
    other = {"kb_server": {"url": "https://kb.private-school.example", "api_key": "sk-secret"}}
    database(root / "lamb/lamb_v4.db", """
        CREATE TABLE LAMB_schema_version (version INTEGER, applied_at INTEGER);
        CREATE TABLE LAMB_organizations (id INTEGER, slug TEXT, config TEXT);
        CREATE TABLE LAMB_Creator_users (id INTEGER, organization_id INTEGER, user_email TEXT, auth_provider TEXT);
        CREATE TABLE LAMB_kb_registry (id INTEGER, kb_id TEXT, kb_name TEXT, owner_user_id INTEGER,
            organization_id INTEGER, is_shared INTEGER);
        CREATE TABLE LAMB_libraries (id TEXT, organization_id INTEGER, name TEXT, owner_user_id INTEGER,
            is_shared INTEGER);
        CREATE TABLE LAMB_library_items (id TEXT, library_id TEXT);
        CREATE TABLE LAMB_assistants (id INTEGER, organization_id INTEGER, name TEXT, description TEXT, owner TEXT,
            api_callback TEXT, system_prompt TEXT, prompt_template TEXT, RAG_endpoint TEXT, RAG_collections TEXT,
            pre_retrieval_endpoint TEXT, post_retrieval_endpoint TEXT, enabled INTEGER);
        CREATE TABLE LAMB_lti_activity_assistants (id INTEGER, activity_id INTEGER, assistant_id INTEGER);
    """, [
        ("LAMB_schema_version", (1, 0)), ("LAMB_schema_version", (63, 0)),
        ("LAMB_organizations", (1, "main", "{}")), ("LAMB_organizations", (2, "own", json.dumps(other))),
        ("LAMB_Creator_users", (7, 1, "teacher@example.edu", "password")),
        ("LAMB_Creator_users", (8, 2, "second@example.edu", "password")),
        ("LAMB_kb_registry", (1, "1", "Biology", 7, 1, 1)),
        ("LAMB_kb_registry", (2, "40", "Biology", 8, 2, 0)),
        ("LAMB_kb_registry", (3, "41", "Biology", 7, 1, 0)),
        ("LAMB_libraries", ("lib", 1, "Biology", 7, 0)),
        ("LAMB_library_items", ("ok", "lib")), ("LAMB_library_items", ("lost", "lib")),
        assistant(1, {"rag_processor": "simple_rag"}, sources="1"),
        assistant(2, {"rag_processor": "context_aware_rag"}, sources="1,99"),
        assistant(3, {"rag_processor": "single_file_rag", "file_path": "7/exam.md"}),
        assistant(4, {"rag_processor": "single_file_rag", "file_path": "8/gone.md"}),
        assistant(5, {"rag_processor": "my_school_rag"}, hook="https://hook.private-school.example"),
        assistant(6, {"rag_processor": "no_rag"}, owner="left@example.edu", template="{user_input}"),
        assistant(7, {"rag_processor": "simple_rag"}, sources="1", template="No place for it"),
        assistant(8, {"rag_processor": "rubric_rag", "rubric_id": "gone"}, template="{user_input}"),
        ("LAMB_lti_activity_assistants", (1, 5, 1)), ("LAMB_lti_activity_assistants", (2, 6, 1)),
    ])
    write(root / "lamb-static/public/7/exam.md", "The leaf exam")
    write(root / "lamb-static/public/7/unused.md", "Another leaf")
    write(root / "lamb-static/img/lamb.png", b"logo")
    write(root / "lamb/creator_sources/7/exam.pdf/exam.pdf", b"%PDF leaf")
    write(root / "lamb/creator_sources/7/exam.pdf/text.json", b"{}")

    # The KB server. File 1 is text, file 2 a PDF with a preview, file 3 lost its original.
    url = "http://localhost:9090/static/"
    def file(key, collection, name, plugin, status, count, size):
        return ("file_registry", (key, collection, "exam", KB + name, url + name, size, plugin, "{}", status, count, "7"))
    write(root / f"kb-static/7/Biology/{A}.txt", "The green leaf turns light into sugar every single day")
    write(root / f"kb-static/7/Biology/{B}.pdf", b"%PDF leaf")
    write(root / f"kb-static/7/Biology/{B}.html", "<h1>Leaf &amp; light</h1><p>Water <b>and</b> air make sugar</p>")
    write(root / f"kb-static/7/Biology/{D}.html", "leaf")
    write(root / "kb-static/7/Biology/forgotten-exam.txt", "Nobody knows this leaf")
    database(root / "kb-data/lamb-kb-server.db", """
        CREATE TABLE collections (id INTEGER, name TEXT, owner TEXT, chromadb_uuid TEXT);
        CREATE TABLE file_registry (id INTEGER, collection_id INTEGER, original_filename TEXT, file_path TEXT,
            file_url TEXT, file_size INTEGER, plugin_name TEXT, plugin_params TEXT, status TEXT,
            document_count INTEGER, owner TEXT);
    """, [
        ("collections", (1, "Biology", "7", "u1")), ("collections", (2, "Old", "7", "u2")),
        file(1, 1, f"7/Biology/{A}.txt", "simple_ingest", "COMPLETED", 3, 54),
        file(2, 1, f"7/Biology/{B}.pdf", "markitdown_ingest", "COMPLETED", 1, 9),
        file(3, 1, f"7/Biology/{C}.txt", "simple_ingest", "COMPLETED", 1, 5),
        file(4, 1, f"7/Biology/{D}.html", "markitdown_ingest", "PROCESSING", 0, 4),
    ])
    tag = sha256(json.dumps([1, 1, f"{A}.txt"]).encode()).hexdigest()
    passages = [
        ("s1", "The green leaf turns light", {"lamb_registry_key": tag}),
        ("s1", "ight into sugar every", {"source": f"{KB}7/Biology/{A}.txt"}),
        ("s1", "into sugar once a week perhaps", {"file_url": f"{url}7/Biology/{A}.txt"}),
        # The converter gave the passage the address of its preview, not of the PDF.
        ("s1", "# Leaf & light\n\nWater **and** air", {"file_url": f"http://old:9090/static/7/Biology/{B}.html"}),
        ("s1", "Typed in by hand about the leaf", {"filename": "exam"}),
        ("s9", "A leaf without a Knowledge Base", {}),
    ]
    rows = [("collections", ("u1",)), ("collections", ("u2",)), ("collections", ("u9",)),
            ("segments", ("s1", "u1")), ("segments", ("s2", "u2")), ("segments", ("s9", "u9"))]
    for key, (segment, text, metadata) in enumerate(passages, 1):
        rows.append(("embeddings", (key, segment)))
        rows += [("embedding_metadata", (key, name, value)) for name, value in
                 {"chroma:document": text, **metadata}.items()]
    database(root / "kb-data/chromadb/chroma.sqlite3", """
        CREATE TABLE collections (id TEXT); CREATE TABLE segments (id TEXT, collection TEXT);
        CREATE TABLE embeddings (id INTEGER, segment_id TEXT);
        CREATE TABLE embedding_metadata (id INTEGER, key TEXT, string_value TEXT);
    """, rows)

    database(root / "library-manager-data/library-manager.db", """
        CREATE TABLE alembic_version (version_num TEXT);
        CREATE TABLE libraries (id TEXT);
        CREATE TABLE content_items (id TEXT, library_id TEXT, organization_id TEXT, source_type TEXT, status TEXT);
    """, [
        ("alembic_version", ("c41d7e60a2f8",)), ("libraries", ("lib",)), ("libraries", ("stray",)),
        ("content_items", ("ok", "lib", "1", "file", "ready")),
        ("content_items", ("hollow", "lib", "1", "file", "ready")),
    ])
    write(root / "library-manager-data/content/1/lib/ok/original/exam.txt", "leaf")
    write(root / "library-manager-data/content/1/lib/ok/content/full.md", "leaf")
    write(root / "library-manager-data/content/1/lib/orphan/content/full.md", "leaf")
    return root


def read(root, **options):
    report = inventory.Inventory(inventory.open_copy(root), **options).run()
    return report, {(entry["kind"], entry["id"]): entry for entry in report["objects"]}


def reasons(objects, kind, key):
    return objects[kind, str(key)].get("reasons", [])


def fingerprint(root):
    return {str(path.relative_to(root)): checksum(path) for path in store_entries(root) if path.is_file()}


def test_two_scans_agree_and_leave_the_copy_alone(school):
    before = fingerprint(school)
    first, _ = read(school)
    assert read(school)[0] == first
    assert fingerprint(school) == before
    assert first["schema"]["lamb_migrations"] == [1, 63]
    assert first["schema"]["library_revision"] == ["c41d7e60a2f8"]
    assert "file_replacements" not in first["schema"]["kb_tables"]
    assert first["organizations_with_their_own_kb_server"] == 1


def test_the_report_holds_nothing_private(school, tmp_path, capsys):
    output = tmp_path / "report.json"
    assert inventory.main([str(school), "--output", str(output)]) == 0
    text = output.read_text() + capsys.readouterr().out
    assert not [word for word in PRIVATE if word.lower() in text.lower()]
    assert output.stat().st_mode & 0o777 == 0o600


def test_knowledge_bases_and_their_passages(school):
    _, objects = read(school)
    main = objects["knowledge_base", "1"]
    assert (main["files"], main["passages"], main["unmatched_passages"], main["shared"]) == (4, 5, 1, True)
    assert main["reasons"] == ["passages_without_a_file"]
    assert reasons(objects, "knowledge_base", 2) == ["not_registered_in_lamb"]
    assert reasons(objects, "knowledge_base", 40) == ["on_another_kb_server"]
    assert reasons(objects, "knowledge_base", 41) == ["missing_from_kb_server"]
    assert reasons(objects, "vector_collection", "u9") == ["not_in_kb_server"]

    text, pdf, lost = (objects["kb_file", str(key)] for key in (1, 2, 3))
    # A cut inside a word is no edit. The third passage says something the file does not.
    assert (text["passages"], text["edited_passages"], text["reasons"]) == (3, 1, ["passages_edited"])
    assert (pdf["state"], pdf["passages"], pdf["edited_passages"]) == ("ready", 1, 0)
    assert pdf["sha256"] != pdf["preview_sha256"]
    assert lost["reasons"] == ["original_missing", "passage_count_differs"]
    assert reasons(objects, "kb_file", 4) == ["import_unfinished", "original_replaced_by_preview"]
    # The preview belongs to its PDF, so only the forgotten file has no record.
    assert [e["store"] for e in objects.values() if e["kind"] == "unclaimed_file"] == ["kb-static"]


def test_the_passages_an_importer_wrote_down_decide_what_was_edited(school):
    folder = school / "kb-static/7/Biology"
    write(folder / f"{A}.txt.json", json.dumps([{"text": "The green leaf turns light"}, {"text": "leaf"}]))
    _, objects = read(school)
    assert objects["kb_file", "1"]["edited_passages"] == 2
    write(folder / f"{A}.txt.json", "[cut short")
    assert read(school)[1]["kb_file", "1"]["edited_passages"] == 3


def test_a_passage_that_fits_two_files_goes_to_neither():
    files = [{"id": key, "collection_id": 1, "file_path": f"/static/{key}.txt", "file_url": "http://kb/same",
              "plugin_name": "simple_ingest", "plugin_params": "{}"} for key in (1, 2)]
    found = inventory.Inventory.match(files, [{"id": 9, "names": {"file_url": "http://kb/same"}}])
    assert (found["passages"], found["ambiguous"]) == (set(), {1, 2})


def test_libraries(school):
    _, objects = read(school)
    assert objects["library", "lib"]["state"] == objects["library_item", "ok"]["state"] == "ready"
    assert reasons(objects, "library", "stray") == ["not_registered_in_lamb"]
    assert reasons(objects, "library_item", "lost") == ["missing_from_library_store"]
    assert reasons(objects, "library_item", "hollow") == [
        "not_registered_in_lamb", "original_missing", "text_missing"]
    assert sum(kind == "library_folder" for kind, _ in objects) == 1


def test_assistants_and_creator_files(school):
    _, objects = read(school)
    assert objects["assistant", "1"]["state"] == "ready" and objects["assistant", "1"]["activities"] == 2
    assert reasons(objects, "assistant", 2) == ["knowledge_base_missing"]
    assert reasons(objects, "assistant", 3) == []
    assert reasons(objects, "assistant", 4) == ["file_missing"]
    assert reasons(objects, "assistant", 5) == ["custom_retrieval", "external_hook"]
    assert reasons(objects, "assistant", 6) == ["owner_missing"]
    assert reasons(objects, "assistant", 7) == ["context_missing_from_template"]
    assert reasons(objects, "assistant", 8) == ["rubric_missing"]  # Its rubric needs no place in the template.
    files = [entry for (kind, _), entry in objects.items() if kind == "creator_file"]
    assert sorted(entry["assistants"] for entry in files) == [0, 0, 1]


def test_the_new_knowledge_bases_have_nothing_to_move(school):
    with closing(sqlite3.connect(school / "lamb/lamb_v4.db")) as c, c:
        c.execute("ALTER TABLE LAMB_kb_registry ADD COLUMN engine TEXT DEFAULT 'kb_server'")
        c.execute("INSERT INTO LAMB_kb_registry VALUES (9, 'new-one', 'Biology', 7, 1, 0, 'lamb')")
        c.execute("UPDATE LAMB_assistants SET RAG_collections='1,new-one' WHERE id=2")
    _, objects = read(school)
    assert objects["new_knowledge_base", "new-one"]["state"] == "ready"
    assert ("knowledge_base", "new-one") not in objects
    assert reasons(objects, "assistant", 2) == []


def test_the_installations_own_kb_address_can_be_named(school):
    _, objects = read(school, kb_addresses=["https://KB.private-school.example:443/"])
    assert reasons(objects, "knowledge_base", 40) == ["missing_from_kb_server"]


def test_it_reads_a_copy_without_the_other_services(school, tmp_path):
    alone = tmp_path / "alone"
    alone.mkdir()
    (school / "lamb").rename(alone / "lamb")
    report, objects = read(alone)
    assert report["missing_stores"] == sorted(set(NATIVE_STORES) - {"lamb"})
    assert reasons(objects, "assistant", 1) == ["knowledge_base_missing"]


@pytest.mark.parametrize("case", ["prefix", "inside", "exists", "empty"])
def test_it_stops_with_a_reason(school, tmp_path, capsys, case):
    (tmp_path / "old.json").write_text("keep")
    (tmp_path / "empty").mkdir()
    arguments = {"prefix": [str(school), "--prefix", "OTHER_"], "empty": [str(tmp_path / "empty")],
                 "inside": [str(school), "--output", str(school / "report.json")],
                 "exists": [str(school), "--output", str(tmp_path / "old.json")]}[case]
    assert inventory.main(arguments) == 1
    error = capsys.readouterr().err
    assert "Inventory stopped" in error and ("Prefixes in this copy: LAMB_" in error) == (case == "prefix")
    assert (tmp_path / "old.json").read_text() == "keep"


def test_two_problems_of_one_knowledge_base_are_both_reported(school):
    with closing(sqlite3.connect(school / "lamb/lamb_v4.db")) as c:
        # Its organization uses another KB server, and the two records name different owners.
        c.execute("UPDATE LAMB_kb_registry SET owner_user_id=8, organization_id=2 WHERE kb_id='1'")
        c.commit()
    report = inventory.Inventory(inventory.open_copy(school), prefix="LAMB_", kb_addresses=[]).run()
    [found] = [entry for entry in report["objects"] if (entry["kind"], entry["id"]) == ("knowledge_base", "1")]
    assert {"owners_differ", "organization_uses_another_kb_server"} <= set(found["reasons"])
