"""Assignment integration of local-socratic-chat, using isolated PostgreSQL fixtures."""
import asyncio
from datetime import datetime
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.classifier import _classification_from_action as observation
from app.answer_evaluation import QualitativeFeedback, TurnEvaluation
from app import socratic_pipeline as pipeline, mission_objectives
from app.schemas import Source, CompletionSummary
from platform_app import store
from platform_tests.test_assignments import draft, publish

SOURCE = Source(document_id='doc', chunk_id='doc:0', title='Code review',
                text='A reviewer checks correctness, consistency and comprehension before a change is submitted.', score=1)


def evaluation(critical=False):
    return QualitativeFeedback(concept='comprehension',
        supported_concepts=('consistency',), missing_concepts=('correctness',), critical_misconception=critical,
        misconception='Review does not guarantee defect-free code.' if critical else None,
        feedback='You explained consistency; also consider correctness.')


def task_config():
    return {'guidance_mode': 'guided', 'prompt': 'What is code review?', 'learning_steps': [{
        'title': 'Code review', 'goal': 'Explain why a teammate reviews a change.',
        'objectives': ['Explain how review improves correctness and shared understanding.'],
        'question': 'Why should Sam review Alex’s change?',
    }]}


def setup_pipeline(monkeypatch, critical=False, action='evaluate_answer', awards_on=None):
    calls = []
    async def classify(message, history, learning_topic=None, *, tutoring_context=None):
        calls.append(('classify', learning_topic, [m.content for m in history]))
        return observation(assistance_boundary="allowed_help", conversation_action=action, concepts=('comprehension',), rewritten_query='comprehension')
    async def assess(message, history, sources, classification, **kwargs):
        calls.append(('evaluate', None))
        feedback = evaluation(critical)
        awards = ()
        if awards_on is not None and not critical and len([c for c in calls if c[0]=='evaluate']) >= awards_on:
            awards = (mission_objectives.ObjectiveAward(0, len(history), message, 'Connects review to correctness and team understanding.'),)
            mission_objectives.apply_awards(kwargs['state'], kwargs['step'], kwargs['step_index'], awards)
        return TurnEvaluation(feedback=feedback, awards=awards)
    async def generate(message, history, sources, **kwargs):
        calls.append(('generate', kwargs))
        return 'Sam can read Alex’s change. How would Sam check that it also works correctly?'
    async def summary(original, latest, history, sources, assessment, reflection, **kwargs):
        calls.append(('summary', original, reflection))
        return CompletionSummary(original_question=original, student_reflection=reflection,
            demonstrated=[latest], final_comment='You connected review to team understanding.',
            misconception_correction=None, scenario_wrap_up='Sam checks Alex’s patch before it joins the project.',
            opening_answer='Code review checks a proposed change with another engineer.')
    monkeypatch.setattr(pipeline, 'classify_message', classify)
    monkeypatch.setattr(pipeline, 'evaluate_turn', assess)
    monkeypatch.setattr(pipeline.rag, 'generate_answer', generate)
    monkeypatch.setattr(pipeline.rag, 'generate_completion_summary', summary)
    monkeypatch.setattr(pipeline.rag, 'retrieve_snapshot', lambda *args, **kw: [SOURCE])
    async def resolve(*args, **kwargs): return None
    monkeypatch.setattr(pipeline, 'resolve_term', resolve)
    return calls


def sample():
    return ({'id':uuid4(), 'tool':'socratic', 'snapshot':{'config':task_config(), 'chunks':[]}},
            {'id':uuid4(), 'messages':[{'role':'assistant','content':'Alex asks Sam to review a patch. Why?'}],
             'engine_state':{'socratic':{'learning_topic':'What is code review?', 'stable_concept':'code review'}}})


def test_stable_topic_and_feedback_survive_different_retrieval_targets(monkeypatch):
    calls=setup_pipeline(monkeypatch, critical=True)
    assignment, attempt=sample()
    result=asyncio.run(pipeline.run_turn(assignment, attempt, 'Review guarantees no bugs.'))
    assert result['socratic']['latest_feedback']['concept']=='comprehension'
    assert result['socratic']['stable_concept']=='code review'
    assert calls[0][1]=='What is code review?'
    generated=next(c[1] for c in calls if c[0]=='generate')
    assert generated['active_learning_step']['title']=='Code review'
    assert generated['assignment_scope'] is True
    assert generated['evaluation'].critical_misconception
    assert generated['evaluation'].feedback.startswith('You explained')
    assert result['socratic']['phase']=='teaching'


def test_critical_misconception_does_not_complete_the_chat(monkeypatch):
    setup_pipeline(monkeypatch, critical=True)
    assignment, attempt=sample()
    result=asyncio.run(pipeline.run_turn(assignment, attempt, 'All bugs must be gone.'))
    assert result['socratic']['phase']=='teaching'


def test_support_is_not_evaluated_for_objective_credit(monkeypatch):
    calls=setup_pipeline(monkeypatch, action='give_support')
    assignment, attempt=sample()
    result=asyncio.run(pipeline.run_turn(assignment, attempt, 'Please explain more clearly.'))
    assert 'assessment' not in result
    assert not any(c[0]=='evaluate' for c in calls)
    assert result['socratic']['phase']=='teaching'
    assert next(c[1] for c in calls if c[0]=='generate')['classification'].conversation_action=='give_support'


@pytest.mark.parametrize('option', ['clarification_index', 'concept_check_option'])
def test_old_option_checks_are_retired_without_model_or_state_changes(monkeypatch, option):
    calls=setup_pipeline(monkeypatch)
    assignment, attempt=sample()
    from copy import deepcopy
    before=deepcopy(attempt)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(pipeline.run_turn(assignment, attempt, 'Explain again', **{option: 0}))
    assert exc.value.status_code==410
    assert calls==[] and attempt==before


def test_student_chosen_reflection_submission_without_scores(client, roster, monkeypatch):
    calls=setup_pipeline(monkeypatch, awards_on=2)
    item,_=draft(client,roster,config=task_config())
    publish(client,roster,item,monkeypatch)
    path=f"/api/platform/assignments/{item['id']}"; h=roster['headers']['student']
    started=client.post(path+'/start',headers=h)
    assert started.status_code==200
    assert client.post(path+'/reflection',headers=h,json={'summary':'Too soon','request_id':str(uuid4())}).status_code==409
    rid=str(uuid4()); body={'message':'Review helps teammates understand a change before it is submitted.','request_id':rid}
    result=client.post(path+'/messages',headers=h,json=body)
    assert result.status_code==200,result.text
    state=result.json()['engine_state']['socratic']
    assert state['phase']=='teaching'
    assert any(c[0]=='generate' for c in calls)
    assert 'last_score' not in state
    assert 'assessment' not in result.json()
    retry=client.post(path+'/messages',headers=h,json=body).json()
    assert retry['messages']==result.json()['messages']
    assert retry['engine_state']==result.json()['engine_state']
    with store.connection() as conn:
        rows=conn.execute('SELECT concept,total_score,evaluation FROM assignment_assessments_platform WHERE attempt_id=%s', (result.json()['id'],)).fetchall()
    assert rows==[]
    assert client.post(path+'/complete',headers=h).status_code==409
    ready=client.post(path+'/messages',headers=h,json={**body,'request_id':str(uuid4())})
    assert ready.status_code==200, ready.text
    assert ready.json()['engine_state']['socratic']['step_readiness']['ready'] is True
    assert client.post(path+'/complete',headers=h).status_code==422
    summary={'summary':'Another engineer checks my change for correctness and whether the team can understand it.', 'request_id':str(uuid4())}
    async def failed(*args, **kwargs): raise RuntimeError('temporary model failure')
    with monkeypatch.context() as failure:
        failure.setattr(pipeline.rag,'generate_completion_summary',failed)
        assert client.post(path+'/reflection',headers=h,json=summary).status_code==503
    assert client.get(path+'/attempt',headers=h).json()['engine_state']['socratic']['phase']=='teaching'
    final=client.post(path+'/reflection',headers=h,json=summary)
    assert final.status_code==200,final.text
    assert final.json()['engine_state']['socratic']['phase']=='ready_to_submit'
    assert final.json()['engine_state']['socratic']['completion_summary']['student_reflection']==summary['summary']
    retry=client.post(path+'/reflection',headers=h,json=summary).json()
    assert retry['messages']==final.json()['messages']
    assert retry['engine_state']==final.json()['engine_state']
    assert len([c for c in calls if c[0]=='summary'])==1
    submitted = client.post(path+'/complete',headers=h).json()
    assert submitted['status']=='completed'
    assert datetime.fromisoformat(submitted['completed_at']) >= datetime.fromisoformat(submitted['created_at'])
    saved = client.get(path+'/attempt',headers=h).json()
    assert saved['completed_at']==submitted['completed_at']
    assert saved['result']['student_reflection']==summary['summary']


def test_account_sharing_requires_explicit_permission_and_can_be_turned_off(client, roster, monkeypatch):
    headers = roster['headers']['student']
    settings_path = '/api/platform/me/socratic-sharing'

    def new_ready_assignment(title):
        assignment, _ = draft(client, roster, title=title, config=task_config())
        publish(client, roster, assignment, monkeypatch)
        path = f"/api/platform/assignments/{assignment['id']}"
        assert client.post(path + '/start', headers=headers).status_code == 200
        with store.locked_attempt(assignment['id'], roster['student']) as (conn, attempt):
            attempt['engine_state']['socratic'].update(
                phase='ready_to_submit', completion_summary={'student_reflection': 'I can explain code review.'},
            )
            state=attempt['engine_state']['socratic']
            step=assignment['config']['learning_steps'][0]
            mission_objectives.apply_awards(state, step, 0, (mission_objectives.ObjectiveAward(0, 1, 'I can explain code review.', 'Connects review to understanding.'),))
            store.save_attempt(conn, attempt)
        return path

    def submit(path, choice):
        return client.post(path + '/complete', headers=headers, json={'sharing_choice': choice})

    assert client.get(settings_path).status_code == 401
    assert client.get(settings_path, headers=roster['headers']['prof']).status_code == 403

    one_time = new_ready_assignment('One submission')
    shared = submit(one_time, 'this_submission').json()['engine_state']['improvement_consent']
    assert shared['allowed'] is True and shared['scope'] == 'submission'
    assert client.get(settings_path, headers=headers).json() == {'allowed': False}

    first = new_ready_assignment('Choose future sharing')
    assert submit(first, 'saved_preference').status_code == 428
    assert client.get(first + '/attempt', headers=headers).json()['status'] == 'in_progress'
    granted = submit(first, 'future_assignments').json()['engine_state']['improvement_consent']
    assert granted['allowed'] is True and granted['scope'] == 'account'
    assert client.get(settings_path, headers=headers).json() == {'allowed': True}
    assert client.get(settings_path, headers=roster['headers']['other_student']).json() == {'allowed': False}

    second = new_ready_assignment('Use saved sharing')
    applied = submit(second, 'saved_preference').json()['engine_state']['improvement_consent']
    assert applied['allowed'] is True and applied['scope'] == 'account'
    assert applied['authorized_at'] == granted['authorized_at']

    assert client.put(settings_path, headers=headers, json={'allowed': False}).json() == {'allowed': False}
    third = new_ready_assignment('Sharing turned off')
    assert submit(third, 'saved_preference').status_code == 428
    assert submit(third, 'without_sharing').json()['engine_state']['improvement_consent']['allowed'] is False
    assert client.get(second + '/attempt', headers=headers).json()['engine_state']['improvement_consent'] == applied


@pytest.mark.parametrize('objective_free', [False, True])
def test_saved_ready_summary_cannot_bypass_final_objective_gate(objective_free):
    assignment, attempt=sample()
    if objective_free:
        assignment['snapshot']['config']={'guidance_mode': 'basic', 'prompt': 'Explain review.'}
    attempt['engine_state']['socratic'].update(phase='ready_to_submit',
        completion_summary={'student_reflection': 'An old saved summary.'},
        step_readiness={'step_index': 0, 'ready': True})
    with pytest.raises(HTTPException) as rejected:
        pipeline.complete(assignment, attempt)
    assert rejected.value.status_code==409
