"""An import's readable course name is a citation, never a download address."""
import json
from types import SimpleNamespace
from unittest.mock import patch

from httpx import Response
import pytest
import respx

from creator_interface import legacy_knowledge
from lamb.aac import document_sources

CONFIG = {"url": "https://kb.test", "token": "synthetic"}
USER = {"id": 13, "email": "teacher@example.invalid"}
ENTRY = {"kb_id": "7", "kb_name": "Notes", "metadata": {}, "is_shared": True, "owner_name": "Ana", "owner_email": "",
         "created_at": 1, "updated_at": 1}
PROOF = {"kind": "course_file", "source_path": "Week 1/L’ecologia 1.pdf", "course_id": 98, "module_id": 31,
         "source_url": "https://school.test/mod/resource/view.php?id=31", "import_id": "withheld"}
FILE = {"id": 81, "original_filename": "L’ecologia 1-a3c324d678bc.pdf",
        "file_url": "/static/13/7/converted.md", "status": "completed"}


def details(provenance):
    respx.get("https://kb.test/collections/7").mock(return_value=Response(200,json={"id":7,"owner":"13","name":"Notes"}))
    rows = [dict(FILE,plugin_params={"moodle_provenance":provenance,"secret":"withheld"})]
    respx.get("https://kb.test/collections/7/files").mock(return_value=Response(200,json=rows))


@pytest.mark.asyncio
@pytest.mark.parametrize("as_json", [True, False])
async def test_list_reads_only_the_source_label_and_ids_and_download_still_uses_the_kb(as_json):
    auth = SimpleNamespace(user=USER,organization={"id":3})
    with respx.mock, patch.object(legacy_knowledge,"connection",return_value=CONFIG), \
         patch.object(document_sources,"LambDatabaseManager") as factory:
        details(json.dumps(PROOF) if as_json else PROOF)
        factory.return_value.user_can_access_kb.return_value = (True, "owner")
        factory.return_value.get_kb_registry_entry.return_value = ENTRY
        ordinary = await legacy_knowledge.details(ENTRY, USER, "owner")
        assert "moodle_source" not in ordinary["files"][0]
        row, = await document_sources.list_sources(auth, "kb", 7)
        assert row["title"] == PROOF["source_path"] and row["filename"] == FILE["original_filename"]
        assert row["citation"] == {"kb_id":7,"file_id":"81","course_id":98,"module_id":31,
                                   "source_path":PROOF["source_path"]}
        assert "withheld" not in json.dumps(row) and "school.test" not in json.dumps(row)
        delivery = respx.get("https://kb.test/static/13/7/converted.md").mock(return_value=Response(200,content=b"Text"))
        assert (await document_sources.resolve(auth,row,download=True)).content == b"Text"
        factory.return_value.user_can_access_kb.return_value = (False, None)
        with pytest.raises(PermissionError):
            await document_sources.resolve(auth,row,download=True)
        assert delivery.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [
    None, "{", [], {"kind":"course_file"}, dict(PROOF,module_id=False), dict(PROOF,course_id=0),
    dict(PROOF,kind=["file"]), dict(PROOF,kind="assignment"), dict(PROOF,source_path="https://school.test/file?token=withheld"),
    dict(PROOF,source_path="a\nb"), dict(PROOF,source_path="../relative.txt"), dict(PROOF,source_path="x"*1001),
])
async def test_unknown_or_broken_metadata_keeps_the_ordinary_kb_citation(value):
    auth = SimpleNamespace(user=USER,organization={"id":3})
    with respx.mock, patch.object(legacy_knowledge,"connection",return_value=CONFIG), \
         patch.object(document_sources,"LambDatabaseManager") as factory:
        details(value)
        factory.return_value.user_can_access_kb.return_value = (True,"shared")
        factory.return_value.get_kb_registry_entry.return_value = ENTRY
        row, = await document_sources.list_sources(auth,"kb",7)
        assert row["title"] == FILE["original_filename"]
        assert row["citation"] == {"kb_id":7,"file_id":"81"}
