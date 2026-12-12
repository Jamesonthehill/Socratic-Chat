from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi import HTTPException

from platform_app import engines, store
from app import socratic_pipeline


def test_shared_login_and_public_frontend(client, roster):
    response = client.post('/api/auth/login', json={'identifier': roster['prof'], 'password': 'platform-test-password'})
    assert response.status_code == 200, response.text
    headers = {'Authorization': 'Bearer ' + response.json()['access_token']}
    assert client.get('/api/platform/tools', headers=headers).status_code == 200
    assert 'PLATFORM_URL' in client.get('/config.js').text
    assert client.get('/').status_code == 200
    frontend = client.get('/platform/professor')
    if frontend.status_code != 503:  # Backend tests also run before the optional UI build.
        assert frontend.status_code == 200
        assert 'LearningLab' in frontend.text


def draft(client, roster, tool='socratic', **changes):
    body = dict(course_id=roster['course'], tool=tool, title='Week 3', instructions='Think carefully.', audience='selected',
                recipient_ids=[roster['student']], config={})
    body.update(changes)
    response = client.post('/api/platform/assignments', headers=roster['headers']['prof'], json=body)
    assert response.status_code == 201, response.text
    return response.json(), body


def task_config():
    return {'guidance_mode': 'guided', 'learning_steps': [{
        'title': 'Review a change', 'goal': 'Explain why another engineer reviews a change.',
        'objectives': ['Explain how review supports correctness and shared understanding.'],
        'scenario': 'Sam reviews Alex’s proposed change before it is merged.',
        'question': 'What should Sam check before the change is merged?',
    }]}


def publish(client, roster, assignment, monkeypatch):
    monkeypatch.setattr(engines, 'publish_snapshot', lambda a: {'config': a['config'], 'chunks': [], 'module_id': str(a['id'])})
    res = client.post(f"/api/platform/assignments/{assignment['id']}/publish", headers=roster['headers']['prof'])
    assert res.status_code == 200, res.text


def test_requires_signed_session_and_professor(client, roster):
    assert client.get('/api/platform/assignments').status_code == 401
    assert client.get('/api/platform/assignments', headers={'X-User-Id':roster['prof']}).status_code == 401
    assert client.post('/api/platform/assignments', headers=roster['headers']['student'], json={}).status_code == 403


def test_professor_catalog_shows_all_courses_but_details_require_membership(client, roster):
    first, _ = draft(client, roster)
    other_course = str(uuid4())
    with store.connection() as conn:
        conn.execute("INSERT INTO courses_platform(id,course_code,title,instructor_id) VALUES (%s,'SE202','Other course',%s)",
                     (other_course, roster['other_prof']))
        conn.execute("""INSERT INTO course_memberships_platform(id,course_id,user_id,course_role,status)
            VALUES (%s,%s,%s,'instructor','approved')""",
            (uuid4(), other_course, roster['other_prof']))
    second = client.post('/api/platform/assignments', headers=roster['headers']['other_prof'], json={
        'course_id': other_course, 'tool': 'reflections', 'title': 'Other teacher activity',
        'instructions': 'Reflect.', 'audience': 'course', 'config': {},
    })
    assert second.status_code == 201, second.text
    second_id = second.json()['id']

    def listed(role):
        response = client.get('/api/platform/assignments', headers=roster['headers'][role])
        assert response.status_code == 200, response.text
        return {item['id'] for item in response.json()
                if item['course_id'] in {roster['course'], other_course}}

    assert listed('prof') == {first['id'], second_id}
    assert listed('other_prof') == {first['id'], second_id}

    # Co-instructors can see the same course, regardless of who created an activity.
    with store.connection() as conn:
        conn.execute("""INSERT INTO course_memberships_platform(id,course_id,user_id,course_role,status)
            VALUES (%s,%s,%s,'instructor','approved')""",
            (uuid4(), roster['course'], roster['other_prof']))
    assert listed('other_prof') == {first['id'], second_id}
    assert client.get('/api/platform/assignments', headers=roster['headers']['other_prof'],
                      params={'course_id': roster['course']}).json()[0]['id'] == first['id']

    with store.connection() as conn:
        conn.execute("""UPDATE course_memberships_platform SET status='rejected'
            WHERE course_id=%s AND user_id=%s""", (roster['course'], roster['other_prof']))
    assert listed('other_prof') == {first['id'], second_id}
    assert client.get('/api/platform/assignments', headers=roster['headers']['other_prof'],
                      params={'course_id': roster['course']}).status_code == 404
    assert client.get(f"/api/platform/assignments/{first['id']}",
                      headers=roster['headers']['other_prof']).status_code == 403


def test_draft_publish_visibility_and_frozen_config(client, roster, monkeypatch):
    item, body = draft(client, roster)
    sid = item['id']; path = f'/api/platform/assignments/{sid}'
    assert client.get(path, headers=roster['headers']['student']).status_code == 404
    assert client.get(path, headers=roster['headers']['other_prof']).status_code == 403
    publish(client, roster, item, monkeypatch)
    visible = client.get(path, headers=roster['headers']['student'])
    assert visible.status_code == 200
    assert 'config' not in visible.json() and 'snapshot' not in visible.json()
    assert client.get(path, headers=roster['headers']['other_student']).status_code == 404
    assert client.post(path+'/start', headers=roster['headers']['other_student']).status_code == 404
    assert client.put(path, headers=roster['headers']['prof'], json=body).status_code == 409
    duplicate = client.post(path+'/duplicate', headers=roster['headers']['prof']).json()
    assert duplicate['status'] == 'draft' and duplicate['id'] != sid


@pytest.mark.parametrize('field', ['concept_check_option', 'clarification_index'])
def test_retired_option_choice_does_not_change_attempt_or_call_model(client, roster, monkeypatch, field):
    item, _ = draft(client, roster, config=task_config())
    publish(client, roster, item, monkeypatch)
    path = f"/api/platform/assignments/{item['id']}"
    headers=roster['headers']['student']
    started=client.post(path+'/start', headers=headers)
    assert started.status_code==200, started.text
    before=started.json()
    async def unexpected(*args, **kwargs):
        pytest.fail('Retired options must not call a classifier or model')
    monkeypatch.setattr(socratic_pipeline, 'classify_message', unexpected)
    answer=client.post(path+'/messages', headers=headers, json={
        'message': 'Selected quiz option', 'request_id': str(uuid4()), field: 0,
    })
    assert answer.status_code==410, answer.text
    saved=client.get(path+'/attempt', headers=headers).json()
    assert saved['messages']==before['messages']
    assert saved['engine_state']==before['engine_state']


def test_socratic_snapshot_survives_material_changes(client, roster, monkeypatch):
    monkeypatch.setattr(socratic_pipeline.db, 'list_rag_files', lambda **kw: [{'document_id':'doc'}])
    chunks = [{'document_id':'doc','chunk_id':'doc:0','course_id':roster['course'],'title':'Notes','text':'An actor is an external role.','embedding':[1.0, 0.0]}]
    monkeypatch.setattr(socratic_pipeline.db, 'snapshot_document_chunks', lambda *_: chunks.copy())
    monkeypatch.setattr(socratic_pipeline.db, 'get_course', lambda *_: {'course_code':'SE101','title':'Software Engineering','description':''})
    monkeypatch.setattr(socratic_pipeline.rag, 'create_embeddings', lambda *_: [[1.0, 0.0]])
    async def answer(*_args, **_kwargs):
        return 'An actor is an external role. What system interaction would you expect?'
    monkeypatch.setattr(socratic_pipeline.rag, 'generate_answer', answer)
    from app.classifier import MessageClassification
    async def classify(*args,**kwargs):
        return MessageClassification(assistance_boundary="allowed_help", source='llm',conversation_action='give_support',target_concepts=('actor',))
    monkeypatch.setattr(socratic_pipeline,'classify_message',classify)
    async def resolve(*args, **kwargs): return None
    monkeypatch.setattr(socratic_pipeline, 'resolve_term', resolve)
    config={'document_ids': ['doc'], 'guidance_mode': 'guided', 'learning_steps': [{
        'title': 'Identify an actor', 'goal': 'Explain why an actor is outside the system.',
        'objectives': ['Explain the external role and its interaction with the system.'],
        'scenario': 'A student uses the registration system to choose a course.',
        'question': 'How is this student an actor in the registration system?',
        'source_chunk_id': 'doc:0', 'evidence_quote': 'An actor is an external role.',
    }]}
    item, _ = draft(client, roster, config=config)
    path=f"/api/platform/assignments/{item['id']}"; h=roster['headers']['student']
    assert client.post(path+'/publish', headers=roster['headers']['prof']).status_code == 200
    chunks.clear()
    started=client.post(path+'/start',headers=h).json()
    assert client.post(path+'/start',headers=h).json()['id']==started['id']
    assert client.post(path+'/complete',headers=h).status_code==409
    rid=str(uuid4()); message={'message':'What is an actor?', 'request_id':rid}
    res=client.post(path+'/messages',headers=h,json=message)
    assert res.status_code==200,res.text
    assert 'external role' in res.json()['messages'][-1]['content']
    assert client.post(path+'/messages',headers=h,json=message).json()['messages']==res.json()['messages']
    assert client.post(path+'/complete',headers=h).status_code==409
    client.post(path+'/messages',headers=h,json={**message,'request_id':str(uuid4())})
    # Message count alone is no longer evidence of mastery.
    assert client.post(path+'/complete',headers=h).status_code == 409
    assert client.get(path+'/attempt',headers=h).json()['status'] == 'in_progress'


def test_cross_course_documents_rejected(client, roster, monkeypatch):
    monkeypatch.setattr(engines.db, 'list_rag_files', lambda **kw:[{'document_id':'owned'}])
    item, body = draft(client,roster,config={'document_ids':['owned']})
    payload = {**body, 'config': {'document_ids': ['someone-elses-doc']}}
    # Current authorization rejects cross-course materials at draft time already.
    assert client.post('/api/platform/assignments', headers=roster['headers']['prof'], json=payload).status_code == 422
    assert client.put(f"/api/platform/assignments/{item['id']}", headers=roster['headers']['prof'], json=payload).status_code == 422
    monkeypatch.setattr(engines.db, 'list_rag_files', lambda **kw: [])
    assert client.post(f"/api/platform/assignments/{item['id']}/publish",headers=roster['headers']['prof']).status_code==422


def test_whole_course_recipients_fixed_at_publish_and_revoke_access(client, roster, monkeypatch):
    item,_=draft(client,roster,audience='course',recipient_ids=[])
    publish(client,roster,item,monkeypatch)
    path=f"/api/platform/assignments/{item['id']}"
    assert client.get(path,headers=roster['headers']['other_student']).status_code==200
    with store.connection() as conn:
        conn.execute("UPDATE course_memberships_platform SET status='rejected' WHERE course_id=%s AND user_id=%s",(roster['course'],roster['student']))
    assert client.get(path,headers=roster['headers']['student']).status_code==404
    assert client.post(path+'/start',headers=roster['headers']['student']).status_code==404


def test_whole_course_assignment_can_publish_without_students(client, roster, monkeypatch):
    with store.connection() as conn:
        conn.execute(
            "DELETE FROM course_memberships_platform WHERE course_id=%s AND course_role='student'",
            (roster["course"],),
        )
    item,_=draft(client,roster,audience='course',recipient_ids=[])
    publish(client,roster,item,monkeypatch)
    published=client.get(f"/api/platform/assignments/{item['id']}",headers=roster['headers']['prof']).json()
    assert published['status']=='published'
    with store.connection() as conn:
        count=conn.execute(
            "SELECT count(*) AS n FROM assignment_recipients_platform WHERE assignment_id=%s",
            (item["id"],),
        ).fetchone()["n"]
    assert count==0


def test_invalid_recipient_rolls_back_draft(client,roster):
    res=client.post('/api/platform/assignments',headers=roster['headers']['prof'],json={'course_id':roster['course'],'tool':'socratic','title':'bad','audience':'selected','recipient_ids':[str(uuid4())]})
    assert res.status_code==422
    # The professor catalog is global; earlier fixtures may own other courses.
    assert client.get('/api/platform/assignments',params={'course_id':roster['course']},headers=roster['headers']['prof']).json()==[]


def test_failed_publish_does_not_expose_draft(client,roster,monkeypatch):
    item,_=draft(client,roster,tool='reflections',config={'sub_topics':['requirements']})
    def unavailable(a): raise HTTPException(503,'Engine unavailable')
    monkeypatch.setattr(engines,'publish_snapshot',unavailable)
    path=f"/api/platform/assignments/{item['id']}"
    assert client.post(path+'/publish',headers=roster['headers']['prof']).status_code==503
    assert client.get(path,headers=roster['headers']['prof']).json()['status']=='draft'
    assert client.get(path,headers=roster['headers']['student']).status_code==404


def test_routes_to_correct_engine_and_resumes(client,roster,monkeypatch):
    item,_=draft(client,roster,tool='reflections',config={'sub_topics':['requirements']})
    publish(client,roster,item,monkeypatch)
    calls=[]
    def remote(t,method,path,**kw):
        calls.append((t,path,kw['json']))
        if path.endswith('/start'):
            return {'greeting':'Hello','total_questions':1}
        return {'reply':'Continue','question_index':1,'total_questions':1}
    monkeypatch.setattr(engines,'call',remote)
    path=f"/api/platform/assignments/{item['id']}"; h=roster['headers']['student']
    started=client.post(path+'/start',headers=h)
    assert started.status_code==200,started.text
    assert calls[0][0]=='reflections' and calls[0][2]['session_id']==started.json()['id']
    assert calls[0][2]['student_id']==roster['student']
    response=client.post(path+'/messages',headers=h,json={'message':'My response','request_id':str(uuid4())})
    assert response.status_code==200,response.text
    assert client.get(path+'/attempt',headers=h).json()['messages']==response.json()['messages']
    before=len(calls)
    client.post(path+'/start',headers=h)
    assert len(calls)==before


def test_retired_student_agent_cannot_be_selected_or_published(client, roster, monkeypatch):
    item, body=draft(client, roster, tool=None)
    response=client.put(f"/api/platform/assignments/{item['id']}",
        headers=roster['headers']['prof'], json={**body, 'tool': 'student-agent'})
    assert response.status_code==422
    # The DB still permits reading historical records; publishing must reject them.
    with store.connection() as conn:
        conn.execute("UPDATE assignments_platform SET tool='student-agent' WHERE id=%s", (item['id'],))
    def unexpected(*args, **kwargs):
        pytest.fail('A retired Student Agent must not make service calls')
    monkeypatch.setattr(engines, 'call', unexpected)
    response=client.post(f"/api/platform/assignments/{item['id']}/publish", headers=roster['headers']['prof'])
    assert response.status_code==404, response.text
    with store.connection() as conn:
        saved=conn.execute('SELECT status,snapshot FROM assignments_platform WHERE id=%s', (item['id'],)).fetchone()
    assert saved['status']=='draft' and saved['snapshot'] is None


def test_start_race_creates_one_attempt(client,roster,monkeypatch):
    item,_=draft(client,roster,config=task_config())
    publish(client,roster,item,monkeypatch)
    path=f"/api/platform/assignments/{item['id']}/start"
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(lambda _:client.post(path,headers=roster['headers']['student']),range(2)))
    assert all(r.status_code==200 for r in responses)
    assert responses[0].json()['id']==responses[1].json()['id']


def test_archive_removes_student_access(client,roster,monkeypatch):
    item,_=draft(client,roster)
    publish(client,roster,item,monkeypatch)
    path=f"/api/platform/assignments/{item['id']}"
    assert client.post(path+'/archive',headers=roster['headers']['prof']).status_code==200
    assert client.get(path,headers=roster['headers']['student']).status_code==404
    assert client.post(path+'/publish',headers=roster['headers']['prof']).status_code==409


def test_moving_to_draft_pauses_access_and_republishes_the_same_assignment(client, roster, monkeypatch):
    item, body = draft(client, roster, config=task_config())
    publish(client, roster, item, monkeypatch)
    path = f"/api/platform/assignments/{item['id']}"
    headers = roster["headers"]
    monkeypatch.setattr(engines, "start", lambda *_: {"messages": [{"role": "assistant", "content": "An opening question."}]})
    started = client.post(path + "/start", headers=headers["student"])
    assert started.status_code == 200, started.text
    before = started.json()
    assert client.post(path + "/unpublish", headers=headers["student"]).status_code == 403
    assert client.post(path + "/unpublish", headers=headers["other_prof"]).status_code == 403

    paused = client.post(path + "/unpublish", headers=headers["prof"])
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "draft"
    assert client.post(path + "/unpublish", headers=headers["prof"]).status_code == 200
    assert client.get(path + "/attempt", headers=headers["student"]).status_code == 404
    assert client.put(path, headers=headers["prof"], json=body).status_code == 409

    def fail_if_rebuilt(_assignment):
        pytest.fail("Republishing should reuse the original snapshot")

    monkeypatch.setattr(engines, "publish_snapshot", fail_if_rebuilt)
    resumed = client.post(path + "/publish", headers=headers["prof"])
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["published_at"] == paused.json()["published_at"]
    after = client.get(path + "/attempt", headers=headers["student"]).json()
    assert after["id"] == before["id"]
    assert after["messages"] == before["messages"]
    assert client.post(path + "/archive", headers=headers["prof"]).status_code == 200
    assert client.post(path + "/unpublish", headers=headers["prof"]).status_code == 409


def test_milestone_hides_history_and_completes_on_submission(client,roster,monkeypatch):
    item,_=draft(client,roster,tool='reflections',config={'module_type':'milestone_based','milestone_prompt':'Reflect','historical_data':'name,challenge,solution\nPrivate name,issue,fix'})
    publish(client,roster,item,monkeypatch)
    path=f"/api/platform/assignments/{item['id']}";h=roster['headers']['student']
    assert 'Private name' not in client.get(path,headers=h).text
    client.post(path+'/start',headers=h)
    monkeypatch.setattr(engines,'call',lambda *a,**kw:{'similar':[{'challenge':'issue','solution':'fix'}]})
    res=client.post(path+'/messages',headers=h,json={'message':'My reflection','request_id':str(uuid4())})
    assert res.json()['status']=='completed'
    assert res.json()['result']['similar'][0]['solution']=='fix'


def test_unassigned_draft_requires_chatbot_before_publishing(client, roster):
    item, body = draft(client, roster, tool=None)
    path = f"/api/platform/assignments/{item['id']}"
    assert item['tool'] is None and item['config'] == {}
    assert client.get(path, headers=roster['headers']['prof']).status_code == 200
    assert client.get(path, headers=roster['headers']['student']).status_code == 404
    blocked = client.post(path + '/publish', headers=roster['headers']['prof'])
    assert blocked.status_code == 422 and 'chatbot' in blocked.json()['detail']
    assert client.put(path, headers=roster['headers']['prof'], json={**body, 'config': {'prompt': 'Hidden default'}}).status_code == 422


@pytest.mark.parametrize('tool,config', [
    ('socratic', task_config()),
    ('reflections', {'sub_topics': ['Explain one design decision']}),
    ('debate', {'scenario': 'Should this team require every change to receive a review?'}),
])
def test_instructor_can_choose_and_change_draft_chatbot(client, roster, monkeypatch, tool, config):
    item, body = draft(client, roster, tool=None)
    path = f"/api/platform/assignments/{item['id']}"
    payload = {**body, 'tool': tool, 'config': config}
    assert client.put(path, headers=roster['headers']['other_prof'], json=payload).status_code == 403
    assert client.put(path, headers=roster['headers']['student'], json=payload).status_code == 403
    chosen = client.put(path, headers=roster['headers']['prof'], json=payload)
    assert chosen.status_code == 200, chosen.text
    saved = chosen.json()
    assert saved['tool'] == tool
    assert saved['title'] == item['title'] and saved['instructions'] == item['instructions']
    assert saved['audience'] == 'selected'
    detail = client.get(path, headers=roster['headers']['prof']).json()
    assert detail['recipient_ids'] == [roster['student']]
    # A change of chatbot must supply settings appropriate to the new chatbot.
    alternate = 'reflections' if tool == 'socratic' else 'socratic'
    switched = client.put(path, headers=roster['headers']['prof'], json={**body, 'tool': alternate, 'config': {}})
    assert switched.status_code == 200, switched.text
    assert switched.json()['tool'] == alternate
    assert client.put(path, headers=roster['headers']['prof'], json=payload).status_code == 200
    publish(client, roster, saved, monkeypatch)
    assert client.put(path, headers=roster['headers']['prof'], json={**body, 'tool': alternate, 'config': {}}).status_code == 409


def test_professor_catalog_includes_other_instructors_and_preserves_access(client, roster):
    # A co-instructor creates an activity in a course owned by someone else.
    with store.connection() as conn:
        conn.execute("""INSERT INTO course_memberships_platform
            (id,course_id,user_id,course_role,status) VALUES (%s,%s,%s,'instructor','approved')""",
            (uuid4(), roster['course'], roster['other_prof']))
    response = client.post('/api/platform/assignments', headers=roster['headers']['other_prof'], json={
        'course_id': roster['course'], 'tool': 'reflections', 'title': 'Co-instructor reflection',
        'instructions': 'Reflect on your learning.', 'audience': 'course',
        'config': {'module_type': 'topic_based', 'required_topics': ['Testing'],
                   'custom_notes': 'Private teaching guidance'},
    })
    assert response.status_code == 201, response.text
    assignment_id = response.json()['id']
    for role in ('prof', 'other_prof'):
        listed = client.get('/api/platform/assignments', headers=roster['headers'][role])
        assert listed.status_code == 200
        item = next(a for a in listed.json() if a['id'] == assignment_id)
        assert item['can_manage'] is True

    # Visibility is global for instructors even without membership in this course.
    with store.connection() as conn:
        conn.execute("DELETE FROM course_memberships_platform WHERE course_id=%s AND user_id=%s",
                     (roster['course'], roster['other_prof']))
    items = client.get('/api/platform/assignments', headers=roster['headers']['other_prof']).json()
    item = next(a for a in items if a['id'] == assignment_id)
    assert item['can_manage'] is False
    assert 'config' not in item and 'snapshot' not in item
    assert client.get(f'/api/platform/assignments/{assignment_id}', headers=roster['headers']['other_prof']).status_code == 403
    assert client.post(f'/api/platform/assignments/{assignment_id}/archive', headers=roster['headers']['other_prof']).status_code == 403
    for role in ('student', 'other_student'):
        items = client.get('/api/platform/assignments', headers=roster['headers'][role]).json()
        assert assignment_id not in {a['id'] for a in items}
    assert client.get('/api/platform/assignments').status_code == 401
