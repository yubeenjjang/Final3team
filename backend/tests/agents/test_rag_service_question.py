import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from agents.rag.service_question import answer_published_festival_question


class _Connection:
    def __init__(self, row):
        self.row = row
        self.sql = None
        self.params = None

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, params):
        self.sql, self.params = sql, params

    def fetchone(self):
        return self.row


class ServiceQuestionTests(unittest.TestCase):
    def setUp(self):
        self.kwargs = dict(
            festival_id="fst_123456", question="언제 시작해요?",
            as_of=datetime(2026, 12, 1, tzinfo=timezone.utc),
            embedding_version="v1", api_key="test-only",
        )

    @patch("agents.rag.service_question.answer_festival_question")
    def test_hidden_festival_skips_embedding_and_answer(self, answer):
        connection = _Connection(None)
        result = answer_published_festival_question(connection, **self.kwargs)
        self.assertEqual(result["decision"], "abstain")
        self.assertEqual(result["source_urls"], [])
        self.assertIn("published_at IS NOT NULL", connection.sql)
        self.assertEqual(connection.params, ("fst_123456",))
        answer.assert_not_called()

    @patch("agents.rag.service_question.answer_festival_question")
    def test_public_festival_flows_to_approved_search(self, answer):
        answer.return_value = {"decision": "answer", "citation_ids": ["D1"]}
        connection = _Connection(("서울빛초롱축제",))
        result = answer_published_festival_question(connection, **self.kwargs)
        self.assertEqual(result["citation_ids"], ["D1"])
        self.assertIs(answer.call_args.args[0], connection)
        self.assertEqual(answer.call_args.kwargs["selected_festival_name"], "서울빛초롱축제")


if __name__ == "__main__":
    unittest.main()
