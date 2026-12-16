"""Provenance validation before pending RAG ingestion."""

import unittest
import json
from datetime import datetime

from agents.rag.ingest_pending import prepare_provenance, store_pending_document


class RagProvenanceTests(unittest.TestCase):
    def test_pending_insert_carries_key_sources_and_earliest_deadline(self):
        class Cursor:
            statements = []
            def __enter__(self):
                return self
            def __exit__(self, *_):
                return False
            def execute(self, sql, params):
                self.statements.append((sql, params))
            def fetchone(self):
                return ("present",) if len(self.statements) == 1 else ("inserted",)

        class Connection:
            def __init__(self):
                self.cur = Cursor()
            def transaction(self):
                return self.cur
            def cursor(self):
                return self.cur

        source = {"title": "공식 근거", "publisher": "기관",
                  "url": "https://example.org/source",
                  "checked_at": "2026-12-01T00:00:00+09:00",
                  "recheck_at": "2026-12-15T00:00:00+09:00"}
        connection = Connection()
        _, inserted = store_pending_document(
            connection, festival_id="fst_123456", title="안전 수칙", category="safety",
            source_url="https://example.org/guide", publisher="팀",
            published_at=None, effective_from=None, effective_to=None,
            collected_at=datetime.fromisoformat("2026-12-09T10:00:00+09:00"),
            chunks=["안내"], embeddings=[[0.0] * 1024],
            embedding_model="sample", embedding_version="v1",
            doc_key="safety-guide-1", basis_sources=[source], authored_by="team")
        self.assertTrue(inserted)
        sql, params = connection.cur.statements[1]
        self.assertIn("doc_key, basis_sources, recheck_at", sql)
        self.assertEqual("safety-guide-1", params[11])
        self.assertEqual(source, json.loads(params[12])[0])
        self.assertEqual(datetime.fromisoformat(source["recheck_at"]), params[13])

    def test_earliest_basis_deadline_becomes_document_deadline(self):
        sources = [
            {"title": "첫 근거", "publisher": "기관", "url": "https://example.org/a",
             "checked_at": "2026-12-01T00:00:00+09:00",
             "recheck_at": "2027-01-01T00:00:00+09:00"},
            {"title": "둘째 근거", "publisher": "기관", "url": "https://example.org/b",
             "checked_at": "2026-12-01T00:00:00+09:00",
             "recheck_at": "2026-12-15T00:00:00+09:00"},
        ]
        key, checked, deadline = prepare_provenance("safety-guide-1", sources)
        self.assertEqual("safety-guide-1", key)
        self.assertEqual(sources, checked)
        self.assertEqual(datetime.fromisoformat("2026-12-15T00:00:00+09:00"), deadline)

    def test_invalid_key_or_basis_shape_is_rejected(self):
        for key in ("Safety-Guide", "safety guide", "-guide", "guide-"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                prepare_provenance(key, None)
        for sources in ("not a list", [{"title": "incomplete"}],
                        [{"title": "x", "publisher": "y", "url": "http://example.org",
                          "checked_at": "2026-12-01T00:00:00+09:00",
                          "recheck_at": "2026-12-15T00:00:00+09:00"}]):
            with self.subTest(sources=sources), self.assertRaises(ValueError):
                prepare_provenance("guide", sources)

    def test_app_guide_requires_deployment_effective_time(self):
        with self.assertRaisesRegex(ValueError, "deployment effective_from"):
            store_pending_document(
                None, festival_id=None, title="앱 안내", category="app_guide",
                source_url="https://example.org/guide", publisher=None,
                published_at=None, effective_from=None, effective_to=None,
                collected_at=datetime.fromisoformat("2026-12-09T10:00:00+09:00"),
                chunks=["안내"], embeddings=[[0.0] * 1024],
                embedding_model="sample", embedding_version="v1",
                app_version="1.0")


if __name__ == "__main__":
    unittest.main()
