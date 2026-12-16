"""Lost-create reconciliation uses both indexes and the original owner."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

from database.models import Base, Collection, MoodleCreation
from database.service import CollectionService
from routers.collections import moodle_destination


class CreationReceiptTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        # Rehearse a database whose collections predate the optional receipt table.
        Collection.__table__.create(engine)
        self.assertNotIn("moodle_creations",inspect(engine).get_table_names())
        Base.metadata.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        self.request = str(uuid4())
        self.index = SimpleNamespace(id=uuid4())
        with patch("database.service.get_chroma_client") as chroma, patch("database.service.get_embedding_function_by_params"):
            chroma.return_value.create_collection.return_value = self.index
            self.kb = CollectionService.create_collection(self.db, 'physics', '7', moodle_creation_id=self.request,
                                                          embeddings_model={'vendor':'openai','model':'local'})

    def test_owner_sql_and_chroma_must_agree(self):
        with patch("routers.collections.get_chroma_client") as chroma:
            for request, owner in [(self.request,'8'),(str(uuid4()),'7')]:
                with self.assertRaises(HTTPException) as error:
                    moodle_destination(request,owner,self.db)
                self.assertEqual(error.exception.status_code,404)
            chroma.assert_not_called()
            chroma.return_value.get_collection.return_value = self.index
            proof = moodle_destination(self.request,'7',self.db)
            self.assertEqual(proof['kb_id'],self.kb.id)
            chroma.return_value.get_collection.return_value = SimpleNamespace(id=uuid4())
            with self.assertRaises(HTTPException) as stale:
                moodle_destination(self.request,'7',self.db)
            self.assertEqual(stale.exception.status_code,404)
            self.kb.chromadb_uuid = str(uuid4())
            self.db.commit()
            with self.assertRaises(HTTPException):
                moodle_destination(self.request,'7',self.db)

    def test_deleting_a_collection_removes_its_receipt(self):
        with patch("database.service.get_chroma_client"):
            self.assertTrue(CollectionService.delete_collection(self.db,self.kb.id))
        self.assertIsNone(self.db.get(MoodleCreation,self.request))
