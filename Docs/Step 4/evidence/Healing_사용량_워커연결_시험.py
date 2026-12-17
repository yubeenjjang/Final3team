import io, json
from api.jobs.healing_worker import build_llm_judges
from agents.healing_usage import HealingUsageRecorder

def test_worker_judges_accept_usage_recorder():
    def opener(request, **kwargs):
        payload=json.loads(request.data)
        context=json.loads(payload['input'][1]['content'])
        if payload['text']['format']['name']=='route_incident_diagnosis':
            answer={'cause':'capacity','reason':'fixture','evidence_refs':[context['metric_id']]}
        else:
            answer={'decision':'select','action':'bounded_queue_adjust','reason':'fixture',
                    'stop_condition':'policy','evidence_refs':context['evidence_refs']}
        return io.BytesIO(json.dumps({'status':'completed','model':'fixture-model',
            'usage':{'input_tokens':12,'output_tokens':3,'total_tokens':15},
            'output':[{'type':'message','content':[{'type':'output_text','text':json.dumps(answer)}]}]}).encode())
    recorder=HealingUsageRecorder(opener,max_calls=8)
    diagnosis,recovery=build_llm_judges(api_key='example',model='fixture-model',urlopen=recorder)
    assert diagnosis({'incident_id':'inc-test','metric_id':'metric-test','facts':{}})['cause']=='capacity'
    assert recovery({'incident_id':'inc-test','cause':'capacity','facts':{},'evidence_refs':['metric-test'],
                     'policy_version':'test','allowed':['bounded_queue_adjust'],'not_allowed':[]})['decision']=='select'
    assert recorder.summary()['http_calls']==2
    assert recorder.summary()['tokens']['total_tokens']==30