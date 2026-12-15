"""Exercise file identity, rollback, access and untouched vectors with a local Chroma collection."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from uuid import uuid4

import chromadb
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from database.connection import get_db
from database.models import Base, Collection, FileRegistry, FileStatus
from routers.collections import router
from services.collections import CollectionsService
from services.file_edits import registry_key, TAG


class FileFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        engine = create_engine("sqlite:///" + str(self.root / "registry.sqlite"), connect_args={"check_same_thread": False})
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        self.kb = Collection(name="books-" + uuid4().hex, owner="7")
        self.db.add(self.kb)
        self.db.commit()
        self.chroma = chromadb.EphemeralClient()
        self.vectors = self.chroma.create_collection(self.kb.name)
        self.addCleanup(self.chroma.delete_collection, self.kb.name)
        self.row = self.original("old", 2)
        self.second = self.original("other", 1)
        self.vectors.add(ids=["a", "b", "c"], documents=["Alpha", "Beta", "Gamma"],
                         embeddings=[[1., 0.], [0., 1.], [1., 1.]],
                         metadatas=[
                             {"filename": Path(self.row.file_path).name, "citation": "old", "chunk_index": 0},
                             {"file_url": self.row.file_url + "#p2", "chunk_index": 1},
                             {TAG: registry_key(self.second), "file_url": self.second.file_url,
                              "citation": self.row.file_url, "chunk_index": 0}])
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)
        self.headers = {"Authorization": "Bearer synthetic-edits"}
        self.path = f"/collections/{self.kb.id}/files/{self.row.id}"
        self.host = Mock()
        self.host.get_collection.return_value = self.vectors
        for target, value in (("dependencies.API_KEY", "synthetic-edits"),
                              ("services.file_edits.get_chroma_client", lambda: self.host),
                              ("services.collections.get_chroma_client", lambda: self.host)):
            edit = patch(target, value)
            edit.start()
            self.addCleanup(edit.stop)

    def original(self, citation, count):
        p = self.root / (uuid4().hex + ".txt")
        p.write_text("File kept intact.")
        item = FileRegistry(collection_id=self.kb.id, owner=self.kb.owner, original_filename="notes.txt",
                            file_path=str(p), file_url="https://kb.invalid/static/" + p.name,
                            plugin_name="simple_ingest", plugin_params={"citation": citation, "chunk_size": 1024},
                            status=FileStatus.COMPLETED, document_count=count)
        self.db.add(item)
        self.db.commit()
        return item

    def snapshot(self):
        r = self.vectors.get(include=["metadatas", "documents", "embeddings"])
        return {key: (m, d, e.tolist()) for key, m, d, e in zip(r["ids"], r["metadatas"], r["documents"], r["embeddings"])}

    def update(self, citation="new", **extras):
        return self.client.patch(self.path + "/metadata", headers=self.headers, json={"citation": citation, **extras})


class FileEdits(FileFixture):
    def test_edit_clear_and_delete_only_the_originals_passages(self):
        before = self.snapshot()
        result = self.update(" New edition ", expected_citation="old")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["chunks"], 2)
        current = self.snapshot()
        self.assertEqual(current["c"], before["c"])
        for key in ("a", "b"):
            self.assertEqual(current[key][1:], before[key][1:])
            self.assertEqual(current[key][0], {**before[key][0], "citation": "New edition"})
        self.assertEqual(self.row.plugin_params, {"citation": "New edition", "chunk_size": 1024})
        self.assertEqual(self.update(expected_citation="old").status_code, 409)
        self.assertEqual(self.snapshot(), current)
        self.assertEqual(self.update("").status_code, 200)
        self.assertNotIn("citation", self.row.plugin_params)
        self.assertNotIn("citation", self.snapshot()["a"][0])
        self.assertEqual(Path(self.row.file_path).read_text(), "File kept intact.")
        self.assertEqual(CollectionsService.get_file_content(self.row.id, self.db)["content"], "Alpha\nBeta")
        self.assertEqual(self.client.delete(self.path, headers=self.headers).status_code, 200)
        self.assertEqual(self.snapshot(), {"c": before["c"]})
        self.assertTrue(Path(self.second.file_path).exists())

    def test_registry_tag_takes_precedence_over_a_matching_file_name(self):
        self.vectors.update(ids=["a", "b", "c"], metadatas=[
            {TAG: registry_key(self.row)}, {TAG: registry_key(self.row)},
            {"filename": Path(self.row.file_path).name}])
        before = self.snapshot()
        self.assertEqual(self.update().status_code, 200)
        self.assertEqual(self.snapshot()["c"], before["c"])

    def test_no_write_on_incomplete_match_wrong_collection_or_pending_upload(self):
        before = self.snapshot()
        self.row.document_count = 3
        self.db.commit()
        self.assertEqual(self.update().status_code, 409)
        self.row.status = FileStatus.PROCESSING
        self.db.commit()
        self.assertEqual(self.update().status_code, 409)
        path = f"/collections/{self.kb.id + 1}/files/{self.row.id}/metadata"
        self.assertEqual(self.client.patch(path, headers=self.headers, json={"citation":"x"}).status_code, 404)
        self.assertEqual(self.snapshot(), before)

    def test_requires_authentication_and_limits_fields(self):
        before = self.snapshot()
        self.assertIn(self.client.patch(self.path + "/metadata", json={"citation": "x"}).status_code, (401, 403))
        for value in (None, True, 7, "x" * 2001):
            self.assertEqual(self.update(value).status_code, 422)
        for key in ("owner", "file_url", TAG, "source", "plugin_params", "moodle_provenance"):
            self.assertEqual(self.update(**{key:"other"}).status_code, 422)
        self.assertEqual(self.snapshot(), before)

    def test_rolls_back_after_vectors_were_changed_or_sql_commit_fails(self):
        before = self.snapshot()
        write = self.vectors.update
        count = 0
        def fail_second(**kwargs):
            nonlocal count
            count += 1
            write(**kwargs)
            if count == 2:
                raise RuntimeError("interrupted vector write")
        with patch("services.file_edits.PAGE", 1), patch.object(self.vectors, "update", side_effect=fail_second):
            self.assertEqual(self.update().status_code, 503)
        self.assertEqual(count, 4)
        self.assertEqual(self.snapshot(), before)
        with patch.object(self.db, "commit", side_effect=RuntimeError("busy")):
            self.assertEqual(self.update().status_code, 503)
        self.assertEqual(self.row.plugin_params["citation"], "old")
        self.assertEqual(self.snapshot(), before)


class RetainedFiles(FileFixture):
    def setUp(self):
        super().setUp()
        from plugins.simple_ingest import SimpleIngestPlugin
        from services.ingestion import IngestionService
        from plugins.base import PluginRegistry
        folder = self.root / self.kb.owner / self.kb.name
        folder.mkdir(parents=True)
        self.source = folder / Path(self.row.file_path).name
        self.original_text = "A book full of green trees in the snow.\n\n" * 17
        self.source.write_text(self.original_text)
        self.row.file_path = str(self.source)
        self.row.file_size = self.source.stat().st_size
        self.db.commit()
        self.body = dict(chunk_size=80, chunk_overlap=10, splitter_type="RecursiveCharacterTextSplitter",
                         expected_revision=self.row.updated_at.isoformat())
        self.embed = Mock(side_effect=lambda texts: [[1., 0.] for _ in texts])
        for overlay in (patch.object(IngestionService, "STATIC_DIR", self.root),
                        patch.dict(PluginRegistry._ingest_plugins, {"simple_ingest": SimpleIngestPlugin}),
                        patch.dict(PluginRegistry._ingest_plugin_modes, {"simple_ingest": "ADVANCED"}),
                        patch("services.file_rebuild.get_embedding_function", return_value=self.embed),
                        patch("services.file_rebuild.get_chroma_client", return_value=self.host),
                        patch("services.replacement.get_chroma_client", return_value=self.host)):
            overlay.start()
            self.addCleanup(overlay.stop)

    def send(self, **overrides):
        return self.client.post(self.path + "/rebuild", json={**self.body, **overrides}, headers=self.headers)

    def test_retained_local_source_and_other_upload_survive_rechunk_and_clear(self):
        before = self.snapshot()
        files = self.client.get(f"/collections/{self.kb.id}/files", headers=self.headers)
        self.assertEqual(files.status_code, 200, files.text)
        self.assertEqual(files.json()[0]["rebuild"]["chunk_size"], 1024)
        self.assertIsNone(files.json()[1]["rebuild"])
        answer = self.send()
        self.assertEqual(answer.status_code, 200, answer.text)
        new = self.snapshot()
        self.assertEqual(new.pop("c"), before["c"])
        self.assertFalse({"a", "b"} & new.keys())
        self.assertEqual(len(new), answer.json()["document_count"])
        self.assertGreater(len(new), 5)
        for meta, text, vector in new.values():
            self.assertEqual(meta[TAG], registry_key(self.row))
            self.assertEqual(meta["citation"], "old")
            self.assertEqual(meta["source"], str(self.source))
            self.assertEqual(meta["file_url"], self.row.file_url)
            self.assertEqual(meta["chunk_overlap"], 10)
            self.assertEqual(vector, [1., 0.])
        self.assertEqual(self.source.read_text(), self.original_text)
        self.assertEqual(self.row.document_count, len(new))
        self.assertEqual(self.row.plugin_params["chunk_size"], 80)
        self.embed.reset_mock()
        self.assertEqual(self.send().status_code, 409)
        self.assertEqual(self.update("").json()["chunks"], len(new))
        self.embed.assert_not_called()
        self.assertEqual(self.client.delete(self.path, headers=self.headers).status_code, 200)
        self.assertEqual(self.snapshot(), {"c": before["c"]})

    def test_unavailable_stale_unsafe_and_invalid_never_embed(self):
        from plugins.base import PluginRegistry
        from services.replacement import building
        before = self.snapshot()
        self.assertEqual(self.client.post(self.path + "/rebuild", json=self.body).status_code, 401)
        for invalid in [{"chunk_overlap": 80}, {"chunk_size": -10}, {"file_url": "secret"},
                        {"splitter_type": "foreign"}, {"chunk_size": True}]:
            self.assertEqual(self.send(**invalid).status_code, 422)
        self.assertEqual(self.send(expected_revision="stale").status_code, 409)
        with building(self.row.id):
            self.assertEqual(self.send().status_code, 409)
        with patch.dict(PluginRegistry._ingest_plugin_modes, {"simple_ingest": "SIMPLIFIED"}):
            self.assertEqual(self.send().status_code, 409)
        moved = self.root / "file.txt"
        self.source.rename(moved)
        self.assertEqual(self.send().status_code, 409)
        self.source.symlink_to(moved)
        self.assertEqual(self.send().status_code, 409)
        self.embed.assert_not_called()
        self.assertEqual(self.snapshot(), before)

    def test_second_embedding_request_and_partial_write_failure_keep_the_old_index(self):
        before = self.snapshot()
        normal = self.embed.side_effect
        self.embed.side_effect = [[[1., 0.]] * 5, RuntimeError("sensitive provider message")]
        r = self.send()
        self.assertEqual(r.status_code, 503)
        self.assertNotIn("sensitive", r.text)
        self.assertEqual(before, self.snapshot())
        self.embed.side_effect = normal
        with patch.object(self.vectors, "add", side_effect=self.partial_add()):
            self.assertEqual(self.send().status_code, 503)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.row.document_count, 2)
        self.assertEqual(self.send().status_code, 200)

    def partial_add(self):
        real_add = self.vectors.add
        def add(**kwargs):
            real_add(**kwargs)
            raise RuntimeError("after writing")
        return add

    def test_citation_changed_during_embedding_wins(self):
        from services.file_edits import edit_citation
        def embed(texts):
            if self.embed.call_count == 1:
                edit_citation(self.db, self.kb.id, self.row.id, "concurrent")
            return [[0., 1.] for _ in texts]
        self.embed.side_effect = embed
        self.assertEqual(self.send().status_code, 409)
        self.assertEqual(self.row.plugin_params["citation"], "concurrent")
        self.assertEqual(set(self.snapshot()), {"a", "b", "c"})

    def test_next_reader_recovers_after_interrupted_switch_at_both_commit_boundaries(self):
        from database.models import FileReplacement
        from services.file_rebuild import rebuild
        from schemas.files import RebuildFile
        from contextlib import nullcontext
        kb_id, file_id = self.kb.id, self.row.id
        before = self.snapshot()
        for published in (0, 1):
            partial = nullcontext() if published else patch.object(self.vectors, "add", side_effect=self.partial_add())
            with partial, patch("services.file_rebuild.recover", side_effect=SystemExit), self.assertRaises(SystemExit):
                rebuild(self.db, kb_id, file_id, RebuildFile(**self.body))
            self.db.close()
            self.assertEqual(self.db.query(FileReplacement).one().published, published)
            self.assertGreater(len(self.snapshot()), 3)
            CollectionsService.get_file_content(file_id, self.db)
            self.assertEqual(self.db.query(FileReplacement).count(), 0)
            if not published:
                self.assertEqual(self.snapshot(), before)
            else:
                self.assertFalse({"a", "b"} & self.snapshot().keys())
                self.assertEqual(self.snapshot()["c"], before["c"])
                self.assertEqual(len(self.snapshot()), 1 + self.db.get(FileRegistry, file_id).document_count)


    def test_pdf_converters_use_original_links_and_leave_existing_previews_alone(self):
        import importlib
        import pymupdf
        from services.file_rebuild import _convert

        pdf = self.source.with_suffix(".pdf")
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((32, 52), "A green tree in a mountain forest.")
            document.save(str(pdf))
        for suffix in [".html", ".md"]:
            pdf.with_suffix(suffix).write_text("Preview retained")
        href = self.row.file_url.replace(".txt", ".pdf")
        for module, name in (("markitdown-ingest-plugin", "MarkItDownIngestPlugin"),
                             ("markitdown_plus_ingest", "MarkItDownPlusPlugin")):
            plugin = getattr(importlib.import_module("plugins." + module), name)()
            docs = _convert(pdf, href, plugin, dict(self.body, citation="page 3"))
            self.assertTrue(docs)
            self.assertIn("green tree", docs[0]["text"])
            meta = docs[0]["metadata"]
            self.assertEqual(meta["citation"], "page 3")
            self.assertEqual(meta["source"], str(pdf))
            self.assertIn(pdf.stem, meta["file_url"])
            if "markdown_file_url" in meta:
                self.assertIn("/" + self.kb.name + "/" + pdf.stem + ".md", meta["markdown_file_url"])
        for suffix in [".html", ".md"]:
            self.assertEqual(pdf.with_suffix(suffix).read_text(), "Preview retained")
