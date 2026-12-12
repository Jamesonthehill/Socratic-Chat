import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.storage import db
from app.instructor import objective_extraction, objectives
from platform_app import engines, store
from app import socratic_pipeline
from platform_tests.test_assignments import draft


def material(roster, text='A reviewer checks correctness and consistency before a change enters the codebase.'):
    fid=db.save_rag_file('review.txt','text/plain',text.encode(),course_id=roster['course'],user_id=roster['prof'])
    did=f'doc-{uuid4()}'
    db.replace_document_chunks(fid,did,'review.txt',[{'text':text}],[[.1]*1536],'text-embedding-3-small',course_id=roster['course'])
    chunk=db.get_document_chunks_for_objectives(fid)[0]['chunk_id']
    return fid,did,chunk


def candidate(chunk):
    return dict(keywords=['code review','correctness'],objective='Explain why another engineer checks a proposed change.',
        prerequisites=['A shared codebase'],success_criteria=['Connects review to correctness'],
        common_misconceptions=['Review is only formatting'],
        diagnostic_question='What should a reviewer check, and why?',source_chunk_ids=[chunk],confidence=.9,evidence_type='explicit')


def fake_model(monkeypatch, chunk):
    requests=[]
    async def completion(key,base,request):
        requests.append(request)
        payload={'objectives':[candidate(chunk),{**candidate('invented-chunk'), 'keywords':['Unsupported idea']}]}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])
    monkeypatch.setattr(objective_extraction,'chat_completion',completion)
    monkeypatch.setattr(objective_extraction.settings,'llm_client_config',lambda purpose:('Groq','test','http://example.invalid','model'))
    return requests


def test_generate_review_edit_and_preserve_reviewed_objectives(client,roster,monkeypatch):
    fid,did,chunk=material(roster);requests=fake_model(monkeypatch,chunk)
    base=f"/api/courses/{roster['course']}";h=roster['headers']['prof']
    generated=client.post(base+f'/documents/{fid}/learning-objectives/generate',headers=h)
    assert generated.status_code==202,generated.text
    status=client.get(base+f'/documents/{fid}/learning-objectives/generation-status',headers=h)
    assert status.json()['status']=='completed' and status.json()['objectives_drafted']==1
    rows=client.get(base+'/learning-objectives',headers=h).json()['objectives']
    assert len(rows)==1 and rows[0]['status']=='draft'
    assert rows[0]['source_chunk_ids']==[chunk]
    assert rows[0]['keywords']==['code review','correctness']
    assert rows[0]['starting_scenario']==''
    properties=requests[0]['response_format']['json_schema']['schema']['properties']['objectives']['items']['properties']
    assert 'keywords' in properties and 'title' not in properties and 'starting_scenario' not in properties
    assert chunk in requests[0]['messages'][1]['content']
    path=base+f"/learning-objectives/{rows[0]['objective_id']}"
    approved=client.patch(path,headers=h,json={'status':'approved','success_criteria':['Checks correctness','Explains consistency']})
    assert approved.status_code==200,approved.text
    assert approved.json()['success_criteria']==['Checks correctness','Explains consistency']
    assert client.post(base+f'/documents/{fid}/learning-objectives/generate',headers=h).status_code==202
    kept=client.get(base+'/learning-objectives',headers=h).json()['objectives']
    assert len(kept)==1 and kept[0]['objective_id']==rows[0]['objective_id'] and kept[0]['status']=='approved'
    rejected=client.patch(path,headers=h,json={'status':'rejected'})
    assert rejected.json()['status']=='rejected'
    assert client.post(base+f'/documents/{fid}/learning-objectives/generate',headers=h).status_code==202
    assert client.get(base+'/learning-objectives',headers=h).json()['objectives'][0]['status']=='rejected'


def test_objective_routes_require_managing_instructor(client,roster,monkeypatch):
    fid,did,chunk=material(roster);fake_model(monkeypatch,chunk)
    base=f"/api/courses/{roster['course']}"
    for role in ('student','other_prof'):
        h=roster['headers'][role]
        assert client.get(base+'/learning-objectives',headers=h).status_code==403
        assert client.post(base+f'/documents/{fid}/learning-objectives/generate',headers=h).status_code==403
        assert client.get(base+f'/documents/{fid}/learning-objectives/generation-status',headers=h).status_code==403
        assert client.patch(base+f'/learning-objectives/{uuid4()}',headers=h,json={'status':'approved'}).status_code==403
    h=roster['headers']['prof']
    assert client.post(base+f'/documents/{uuid4()}/learning-objectives/generate',headers=h).status_code==404
    assert client.patch(base+f'/learning-objectives/{uuid4()}',headers=h,json={'status':'approved'}).status_code==404
    assert client.patch(base+f'/learning-objectives/{uuid4()}',headers=h,json={'source_chunk_ids':[chunk]}).status_code==422


def test_generation_failure_and_concurrent_request_preserve_existing_objectives(client,roster,monkeypatch):
    fid,did,chunk=material(roster);db.replace_document_learning_objectives(fid,roster['course'],[candidate(chunk)])
    base=f"/api/courses/{roster['course']}";h=roster['headers']['prof'];path=base+f'/documents/{fid}/learning-objectives/generate'
    async def fail(*args):raise RuntimeError('model unavailable')
    monkeypatch.setattr('app.instructor.objectives.extract_and_save_learning_objectives',fail)
    assert client.post(path,headers=h).status_code==202
    assert client.get(path.replace('/generate','/generation-status'),headers=h).json()['status']=='failed'
    assert len(client.get(base+'/learning-objectives',headers=h).json()['objectives'])==1
    with store.connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(f'objective-generation:{fid}',))
        assert client.post(path,headers=h).status_code==202
        assert client.get(path.replace('/generate','/generation-status'),headers=h).json()['status']=='failed'






def test_deleting_document_cascades_objectives_without_changing_published_snapshot(client,roster):
    fid,did,chunk=material(roster);db.replace_document_learning_objectives(fid,roster['course'],[candidate(chunk)])
    assert db.list_course_learning_objectives(roster['course'])
    response=client.delete(f"/api/courses/{roster['course']}/documents/{fid}",headers=roster['headers']['prof'])
    assert response.status_code==200,response.text
    assert db.list_course_learning_objectives(roster['course'])==[]


def test_keyword_updates_are_validated_and_old_scenario_fields_are_not_editable(client,roster):
    fid,did,chunk=material(roster)
    db.replace_document_learning_objectives(fid,roster['course'],[candidate(chunk)])
    obj=db.list_course_learning_objectives(roster['course'])[0]
    path=f"/api/courses/{roster['course']}/learning-objectives/{obj['objective_id']}";h=roster['headers']['prof']
    updated=client.patch(path,headers=h,json={'keywords':[' code review ','Code Review',' correctness ']})
    assert updated.status_code==200,updated.text
    assert updated.json()['keywords']==['code review','correctness']
    for body in [{'keywords':[]},{'keywords':[' ']},{'keywords':['x'*121]},{'title':'Old title'},{'starting_scenario':'A mandatory scenario'}]:
        assert client.patch(path,headers=h,json=body).status_code==422


def test_keywords_backfill_preserves_reviewed_legacy_rows(roster):
    from pathlib import Path
    from uuid import UUID
    fid,did,chunk=material(roster)
    oid=uuid4()
    with store.connection() as conn:
        conn.execute("""INSERT INTO learning_objectives_platform
            (id,course_id,file_id,title,objective_text,starting_scenario,diagnostic_question,source_chunk_ids,evidence_type,confidence,status)
            VALUES (%s,%s,%s,'Legacy review topic','Explain code review.','Legacy saved scenario','What should a reviewer check?','[]','explicit',.9,'approved')""",(oid,roster['course'],fid))
        conn.execute((Path(__file__).parents[1]/'platform_app/migrations/009_objective_keywords.sql').read_text())
        row=conn.execute('SELECT keywords,status,starting_scenario FROM learning_objectives_platform WHERE id=%s',(oid,)).fetchone()
    assert row['keywords']==['Legacy review topic']
    assert row['status']=='approved'
    assert row['starting_scenario']=='Legacy saved scenario'










def test_assignment_keyword_validation_rejects_blank_and_excess_values(client,roster):
    body=dict(course_id=roster['course'],tool='socratic',title='Keywords',audience='course')
    for words in [[' '],['x'*121],[str(i) for i in range(9)]]:
        response=client.post('/api/platform/assignments',headers=roster['headers']['prof'],json={**body,'config':{'keywords':words}})
        assert response.status_code==422,response.text




def task_config(document_id, chunk_id):
    return {'guidance_mode': 'guided', 'document_ids': [document_id], 'learning_steps': [{
        'title': 'Review a change', 'goal': 'Explain why another engineer checks a proposed change.',
        'objectives': ['Connect code review to correctness and shared understanding.'],
        'scenario': 'Sam checks Alex’s proposed change before it joins the shared codebase.',
        'question': 'What should Sam check before the change is merged?',
        'evidence_quote': 'A reviewer checks correctness and consistency before a change enters the codebase.',
        'source_chunk_id': chunk_id,
    }]}


def test_task_objectives_and_selected_evidence_freeze_at_publish(client, roster):
    fid, did, chunk=material(roster)
    _, _, private_chunk=material(roster, 'An unrelated document about user interfaces.')
    config=task_config(did, chunk)
    item, body=draft(client, roster, config=config)
    path=f"/api/platform/assignments/{item['id']}"
    response=client.post(path+'/publish', headers=roster['headers']['prof'])
    assert response.status_code==200, response.text
    with store.connection() as conn:
        snapshot=conn.execute('SELECT snapshot FROM assignments_platform WHERE id=%s', (item['id'],)).fetchone()['snapshot']
    assert [c['chunk_id'] for c in snapshot['chunks']]==[chunk]
    assert private_chunk not in json.dumps(snapshot)
    assert snapshot['config']['learning_steps'][0]['objectives']==config['learning_steps'][0]['objectives']
    assert snapshot['learning_objective'] is None
    assert snapshot['keyword_glossary']==[]
    db.delete_course_document(fid, roster["course"])
    started=client.post(path+'/start', headers=roster['headers']['student'])
    assert started.status_code==200, started.text
    assert started.json()['messages'][0]['content'].endswith(config['learning_steps'][0]['question'])
    assert config['learning_steps'][0]['scenario'] in started.json()['messages'][0]['content']
    assert 'objective_keywords' not in started.json()['engine_state']['socratic']


def test_publish_rejects_an_objective_quote_outside_selected_documents(client, roster):
    _, did, chunk=material(roster)
    _, other_did, _=material(roster, 'An unrelated document about user interfaces.')
    item, _=draft(client, roster, config=task_config(other_did, chunk))
    response=client.post(f"/api/platform/assignments/{item['id']}/publish", headers=roster['headers']['prof'])
    assert response.status_code==422
    assert 'selected indexed documents' in response.json()['detail']


@pytest.mark.parametrize('config', [
    {'keywords': ['code review']},
    {'guidance_mode': 'basic', 'prompt': 'What is code review?'},
    {'guidance_mode': 'guided', 'learning_steps': [{'title': 'Review', 'goal': 'Explain code review.'}]},
])
def test_legacy_keyword_or_basic_snapshot_cannot_start(config):
    assignment={'tool': 'socratic', 'title': 'Legacy review', 'snapshot': {
        'config': config, 'approved_keywords': ['code review'],
        'learning_objective': {**candidate('old-chunk'), 'objective_id': str(uuid4())},
    }}
    with pytest.raises(HTTPException) as retired:
        engines.start(assignment, {})
    assert retired.value.status_code==409
    assert 'explicit objectives' in retired.value.detail


def test_approved_document_keywords_cannot_replace_explicit_task_objectives(client, roster):
    fid, did, chunk=material(roster)
    db.replace_document_learning_objectives(fid, roster['course'], [candidate(chunk)])
    objective=db.list_course_learning_objectives(roster['course'])[0]
    db.update_course_learning_objective(roster['course'], objective['objective_id'], {'status': 'approved'})
    item, _=draft(client, roster, config={'document_ids': [did], 'learning_objective_id': objective['objective_id']})
    response=client.post(f"/api/platform/assignments/{item['id']}/publish", headers=roster['headers']['prof'])
    assert response.status_code==422
    assert 'explicit objectives' in response.json()['detail']


def test_instructor_can_migrate_published_basic_settings_without_replacing_history(client, roster):
    from psycopg.types.json import Jsonb
    _, did, chunk=material(roster)
    config=task_config(did, chunk)
    item, _=draft(client, roster, config=config)
    path=f"/api/platform/assignments/{item['id']}"
    assert client.post(path+'/publish', headers=roster['headers']['prof']).status_code==200
    started=client.post(path+'/start', headers=roster['headers']['student'])
    assert started.status_code==200, started.text
    before=started.json()
    with store.connection() as conn:
        saved=conn.execute('SELECT snapshot FROM assignments_platform WHERE id=%s', (item['id'],)).fetchone()['snapshot']
        legacy={**config, 'guidance_mode': 'basic', 'learning_steps': []}
        conn.execute('UPDATE assignments_platform SET config=%s, snapshot=%s WHERE id=%s',
            (Jsonb(legacy), Jsonb({**saved, 'config': legacy}), item['id']))
    edit={'instructions': 'Explain the review using your own reasoning.', 'prompt': 'Consider Sam’s review.',
          'learning_steps': config['learning_steps']}
    assert client.patch(path+'/socratic-settings', headers=roster['headers']['student'], json=edit).status_code==403
    assert client.patch(path+'/socratic-settings', headers=roster['headers']['other_prof'], json=edit).status_code==403
    migrated=client.patch(path+'/socratic-settings', headers=roster['headers']['prof'], json=edit)
    assert migrated.status_code==200, migrated.text
    assert migrated.json()['config']['guidance_mode']=='guided'
    assert migrated.json()['config']['learning_steps'][0]['objectives']==config['learning_steps'][0]['objectives']
    after=client.get(path+'/attempt', headers=roster['headers']['student']).json()
    assert after['id']==before['id'] and after['messages']==before['messages']
    with store.connection() as conn:
        snapshot=conn.execute('SELECT snapshot FROM assignments_platform WHERE id=%s', (item['id'],)).fetchone()['snapshot']
    assert snapshot['chunks']==saved['chunks']



def test_generation_status_cannot_expose_another_courses_document_job(client, roster, monkeypatch):
    owned_file, _, _ = material(roster)
    foreign_course = db.create_course(roster["other_prof"], "OTHER101", "Another instructor's course")
    foreign_roster = {**roster, "course": str(foreign_course["course_id"]), "prof": roster["other_prof"]}
    foreign_file, _, _ = material(foreign_roster)
    private_name = "private-course-material.pdf"
    monkeypatch.setitem(objectives._generation_jobs, str(foreign_file), {
        "status": "running", "message": f"Generating draft learning objectives from {private_name}.",
    })
    base = f"/api/courses/{roster['course']}/documents"
    headers = roster["headers"]["prof"]
    denied = client.get(base + f"/{foreign_file}/learning-objectives/generation-status", headers=headers)
    assert denied.status_code == 404, denied.text
    assert private_name not in denied.text
    allowed = client.get(base + f"/{owned_file}/learning-objectives/generation-status", headers=headers)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["status"] == "idle"
