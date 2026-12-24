import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from shared.db import session
namespace = {}
source = Path('/tmp/review_search.py').read_text()
exec(compile(source, 'review_search.py', 'exec'), namespace)
raw = session._service_engine().raw_connection()
results = {}
try:
    with raw.cursor() as cur:
        cur.execute('CREATE TEMP TABLE rag_documents (document_id uuid, title text, source_url text, publisher text, authored_by text, basis_sources jsonb, festival_id text, app_version text, category text, doc_key text, approval_status text, approved_at timestamptz, recheck_at timestamptz, effective_from timestamptz, effective_to timestamptz)')
        cur.execute('CREATE TEMP TABLE rag_chunks (chunk_id uuid, document_id uuid, content text, embedding vector(1024), embedding_model text, embedding_version text, metadata jsonb)')
        def add(key, section, status='approved', bases=True, extra=None):
            ident = uuid4()
            cur.execute("INSERT INTO pg_temp.rag_documents VALUES (%s,%s,'https://example.test/source','fixture','team',%s::jsonb,NULL,NULL,'safety',%s,%s,now()-interval '1 day',now()+interval '1 day',now()-interval '1 day',NULL)", (ident,key,json.dumps([{'url':'https://example.test/basis'}] if bases else []),key,status))
            meta = {'knowledge_category':'companion_safety','license_status':'verified','section_id':section, **(extra or {})}
            cur.execute("INSERT INTO pg_temp.rag_chunks VALUES (%s,%s,%s,array_fill(1.0::real,ARRAY[1024])::vector,'text-embedding-3-small','review',%s::jsonb)",(uuid4(),ident,key,json.dumps(meta)))
            return ident
        old=add('old-guide','K04-01')
        keep=add('old-guide','K04-02')
        new=add('new-guide','K04-03',status='pending',extra={'supersedes':['old-guide'],'retired_section_ids':['K04-01']})
        sql=namespace['CHAT_SEARCH_SQL'].replace('public.rag_documents','pg_temp.rag_documents').replace('public.rag_chunks','pg_temp.rag_chunks')
        params={'vector':'['+','.join(['1']*1024)+']','now':datetime.now(timezone.utc),'category':'companion_safety','stored_category':'safety','festival_id':None,'app_version':None,'region':None,'model':'text-embedding-3-small','version':'review','max_distance':0.35,'limit':10}
        def run(label):
            cur.execute(sql,params)
            results[label]=sorted(row[1]+':'+row[14] for row in cur.fetchall())
        run('replacement_pending')
        cur.execute("UPDATE pg_temp.rag_documents SET approval_status='approved' WHERE document_id=%s",(new,))
        run('replacement_approved')
        cur.execute("UPDATE pg_temp.rag_documents SET basis_sources='[]'::jsonb WHERE document_id=%s",(new,))
        run('replacement_without_publishable_basis')
        cur.execute("UPDATE pg_temp.rag_documents SET basis_sources='[{\"url\":\"https://example.test/basis\"}]'::jsonb WHERE document_id=%s",(new,))
        cur.execute("UPDATE pg_temp.rag_chunks SET metadata=metadata || '{\"region\":\"seoul\"}'::jsonb WHERE document_id=%s",(new,))
        params['region']='busan'
        run('replacement_outside_requested_region')
    assert results['replacement_pending']==['old-guide:K04-01','old-guide:K04-02']
    assert results['replacement_approved']==['new-guide:K04-03','old-guide:K04-02']
    print(json.dumps(results,ensure_ascii=False,indent=2))
finally:
    raw.rollback()
    raw.close()