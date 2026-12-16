"""Exercise the authenticated router and real SQLite queries without a vector service."""
from datetime import datetime, timedelta
from time import perf_counter
from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from database.connection import get_db
from database.models import Base, Collection, FileRegistry, FileStatus
from routers.collections import router


class OwnedCollectionPages(TestCase):
    @classmethod
    def setUpClass(cls):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        cls.addClassCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            db.bulk_insert_mappings(Collection, [
                dict(id=i+1, owner="other" if i == 5000 else "42", name=f"Grid {i:05}",
                     description="GÈNERE 100%_Real" if i in (0, 5000) else None,
                     creation_date=datetime(2026, 1, 1)+timedelta(days=i // 2),
                     embeddings_model={"apikey": "private-value"})
                for i in range(5001)
            ])
            for status, cid, count in ((FileStatus.COMPLETED, 2, 5), (FileStatus.COMPLETED, 2, 3),
                                       (FileStatus.COMPLETED, 3, 7), (FileStatus.DELETED, 4, 99),
                                       (FileStatus.PROCESSING, 5, 65), (FileStatus.FAILED, 6, 55)):
                db.add(FileRegistry(collection_id=cid, owner="42", document_count=count, status=status,
                                    original_filename="doc", file_path="doc", file_url="doc", plugin_name="text"))
            db.commit()

        def db_session():
            with Session(engine) as db:
                yield db

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = db_session
        cls.client = TestClient(app)
        cls.addClassCleanup(cls.client.close)
        cls.headers = {"Authorization": "Bearer synthetic"}
        key = patch("dependencies.API_KEY", "synthetic")
        key.start()
        cls.addClassCleanup(key.stop)

    def page(self, **params):
        return self.client.get("/collections/page", params={"owner": "42", **params}, headers=self.headers)

    def test_authentication_and_validation(self):
        self.assertIn(self.client.get("/collections/page?owner=42").status_code, (401, 403))
        for params in ({"owner": ""}, {"limit": 0}, {"limit": 101}, {"offset": -1},
                       {"sort_by": "owner"}, {"sort_order": "last"}, {"search": "x"*257}):
            self.assertEqual(self.page(**params).status_code, 422, params)

    def test_scope_and_safe_projection(self):
        response = self.page(search="gènere 100%_")
        self.assertEqual(response.status_code, 200, response.text[:160])
        self.assertNotIn("private-value", response.text)
        data = response.json()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["id"], 1)
        self.assertEqual(set(data["items"][0]), {"id", "owner", "name", "description", "creation_date", "document_count"})

    def test_date_ties_and_last_page(self):
        self.assertEqual([row["id"] for row in self.page(limit=2).json()["items"]], [5000, 4999])
        data = self.page(search="grid", sort_by="name", sort_order="asc", offset=4998).json()
        self.assertEqual(data["total"], 5000)
        self.assertEqual([row["id"] for row in data["items"]], [4999, 5000])

    def test_document_counts_before_paging(self):
        start = perf_counter()
        data = self.page(sort_by="document_count", limit=3).json()
        print("5k collections, indexed document sort", round(1000 * (perf_counter()-start), 1), "ms")
        self.assertEqual(data["total"], 5000)
        self.assertEqual([(i["id"], i["document_count"]) for i in data["items"]], [(2, 8), (3, 7), (5000, 0)])
