"""App-guide answers must use current, approved, source-bearing evidence."""

import json
import unittest
from datetime import datetime
from io import BytesIO
from unittest.mock import patch

from agents.rag.answer_question import (
    answer_app_guide_question, answer_from_app_guide_retrieval,
    generate_openai_app_guide_answer,
)
from agents.rag.retrieve_question import retrieve_app_guide_question
from agents.rag.service_question import answer_current_app_guide_question


AS_OF = datetime.fromisoformat("2026-12-09T10:00:00+09:00")
ROW = {"chunk_id": "C1", "document_id": "D1", "festival_id": None,
       "app_version": "1.0", "source_url": "https://example.org/guide",
       "content": "신고 버튼은 동행 상세에서 누릅니다."}
RETRIEVAL = {"status": "candidates", "app_version": "1.0", "candidates": [ROW],
             "embedding_model": "text-embedding-3-small", "embedding_version": "v1"}


class AppGuideAnswerTests(unittest.TestCase):
    def test_retrieve_validates_version_and_source_before_answer(self):
        with (patch("agents.rag.retrieve_question.embed_texts",
                    return_value=([[0.0] * 1024], {"total_tokens": 3})),
              patch("agents.rag.retrieve_question.search_app_guide_evidence",
                    return_value=[ROW]) as search):
            result = retrieve_app_guide_question(object(), app_version="1.0", question="신고 방법?",
                as_of=AS_OF, embedding_version="v1", api_key="test-key")
        self.assertEqual(result["candidates"], [ROW])
        self.assertEqual(search.call_args.kwargs["app_version"], "1.0")
        for bad in ({**ROW, "app_version": "0.9"}, {**ROW, "source_url": "http://example.org"},
                    {**ROW, "festival_id": "fst_other"}):
            with (self.subTest(bad=bad),
                  patch("agents.rag.retrieve_question.embed_texts",
                        return_value=([[0.0] * 1024], {})),
                  patch("agents.rag.retrieve_question.search_app_guide_evidence", return_value=[bad])):
                with self.assertRaises(ValueError):
                    retrieve_app_guide_question(object(), app_version="1.0", question="신고 방법?",
                        as_of=AS_OF, embedding_version="v1", api_key="test-key")

    def test_answer_keeps_only_approved_citation(self):
        decision = lambda *_: {"decision": "answer", "answer": "동행 상세에서 신고하세요.",
                               "citation_ids": ["D1"]}
        result = answer_from_app_guide_retrieval(RETRIEVAL, question="신고 방법?", generate=decision)
        self.assertEqual(result["source_urls"], [ROW["source_url"]])
        with self.assertRaisesRegex(ValueError, "cites"):
            answer_from_app_guide_retrieval(RETRIEVAL, question="신고 방법?",
                generate=lambda *_: {"decision": "answer", "answer": "추측", "citation_ids": ["D2"]})

    def test_no_evidence_abstains_without_model_call(self):
        with patch("agents.rag.answer_question.retrieve_app_guide_question",
                   return_value={**RETRIEVAL, "status": "no_evidence", "candidates": []}):
            result = answer_app_guide_question(None, app_version="1.0", question="신고 방법?",
                as_of=AS_OF, embedding_version="v1", api_key="test-key",
                generate=lambda *_: self.fail("model must not run"))
        self.assertEqual(result["decision"], "abstain")
        self.assertEqual(result["source_urls"], [])

    def test_server_version_is_required_and_cannot_come_from_question(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(ValueError, "APP_GUIDE_VERSION"):
                answer_current_app_guide_question(None, question="버전 1.0 신고 방법?",
                    as_of=AS_OF, embedding_version="v1", api_key="test-key")
        with (patch.dict("os.environ", {"APP_GUIDE_VERSION": "1.0"}),
              patch("agents.rag.service_question.answer_app_guide_question",
                    return_value={"decision": "abstain"}) as answer):
            answer_current_app_guide_question(None, question="버전 0.9 신고 방법?",
                as_of=AS_OF, embedding_version="v1", api_key="test-key")
        self.assertEqual(answer.call_args.kwargs["app_version"], "1.0")

    def test_generator_receives_only_supplied_guide_evidence(self):
        captured = {}

        class Response(BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.close()

        def fake_open(req, timeout):
            captured["payload"] = json.loads(req.data)
            body = {"status": "completed", "output": [{"type": "message", "content": [
                {"type": "output_text", "text": json.dumps({"decision": "answer",
                    "answer": "상세에서 신고", "citation_ids": ["D1"], "reason": "guide"})}]}]}
            return Response(json.dumps(body).encode())

        generate_openai_app_guide_answer("신고 방법?", "1.0", [ROW],
            api_key="test-key", urlopen=fake_open)
        self.assertFalse(captured["payload"]["store"])
        content = json.loads(captured["payload"]["input"][1]["content"])
        self.assertEqual(content["app_version"], "1.0")
        self.assertEqual([item["document_id"] for item in content["evidence"]], ["D1"])


if __name__ == "__main__":
    unittest.main()
