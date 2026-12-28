import io
import json
from datetime import datetime, timezone
from unittest.mock import MagicMock
from agents.rag import assistant_chat as chat
from agents.rag import search
from agents.rag.relevance import answer_relevant_passages


def test_review_pack_is_forwarded_with_standard_compose_host(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','example')
    monkeypatch.setenv('ASSISTANT_RAG_EMBEDDING_VERSION','test')
    monkeypatch.setenv('DB_HOST','db')
    monkeypatch.setenv('ASSISTANT_RAG_LOCAL_REVIEW_PACK','pdf-v13-local-review')
    monkeypatch.setattr(chat,'embed_texts',lambda *a,**k: ([[0.0]*1024],0))
    monkeypatch.setattr(chat.sessions,'_service_engine',lambda: MagicMock())
    seen={}
    def shortlist(*a,**kw):
        seen.update(kw)
        return []
    monkeypatch.setattr(chat,'search_chat_candidates',shortlist)
    chat.approved_knowledge('동행 참가비 안전',('companion_safety',),None)
    assert seen['local_review_pack']=='pdf-v13-local-review'
    assert "d.approval_status = 'pending'" in search.CHAT_SEARCH_SQL
    assert "'pending_review'" in search.CHAT_SEARCH_SQL


def test_pdf_evidence_can_return_without_any_reference():
    row={'document_id':'doc_probe','title':'검토용 문서','publisher':'팀','authored_by':'team',
         'source_url':'https://example.org/document','basis_sources':[],
         'chunk_source_urls':['https://example.org/unregistered'],
         'content':'K04-01 시험 본문','pdf_section':'K04-01 / PDF 1쪽',
         'local_review_pack':'pdf-v13-local-review'}
    evidence=chat._as_evidence(row,'companion_safety',datetime.now(timezone.utc))
    assert evidence is not None
    assert evidence.source_url is None and not evidence.references


def test_generated_pdf_answer_checks_id_and_style_but_not_fact_match():
    answer='이 축제의 수유실은 24시간 무료로 운영됩니다.'
    body={'accessibility':{'passage_id':'passage_A','answer':answer}}
    response={'status':'completed','output':[{'type':'message','content':[{'type':'output_text','text':json.dumps(body)}]}]}
    def fake_open(*a,**kw):
        return io.BytesIO(json.dumps(response).encode())
    selected=answer_relevant_passages('수유실이 있어요?',{'accessibility':[{'content':'K02-06 수유실\n실제 위치와 운영 여부는 해당 회차 운영 안내에서 확인해야 합니다.'}]},api_key='example',model='test',urlopen=fake_open)
    assert selected=={'accessibility':(0,answer)}