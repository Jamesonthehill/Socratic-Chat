import asyncio
from contextlib import contextmanager
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from app import answer_evaluation as evaluator, mission_objectives as missions, socratic_pipeline as pipeline
from app.classifier import _classification_from_action
from app.schemas import ChatMessage, Source
from app.tutoring_guardrails import GuardrailResult
from app.instructor import socratic_setup
from platform_app import routes
from platform_app.schemas import SocraticLearningStep

STEP = {'title': 'Check supplies', 'goal': 'Explain why supplies must be checked before payment.',
        'scenario': 'A customer orders a sandwich but there is no bread.',
        'question': 'Why check supplies before collecting coins?',
        'objectives': ['Explain why stock is checked before payment.', 'Explain what to do when ingredients are missing.']}
SOURCE = Source(document_id='d', chunk_id='c', title='Requirements', score=.9,
                text='Check supplies before payment. Reject an order with missing ingredients without collecting money.')
ANSWER = 'Check stock first to avoid taking money for an order we cannot make. If bread is missing, reject the order without collecting coins.'


def feedback(**changes):
    return {
        'concept': 'supplies', 'supported_concepts': ['checking stock before payment'],
        'missing_concepts': [], 'critical_misconception': False, 'misconception': None,
        'feedback': 'You connected checking supplies with avoiding an impossible order.', **changes,
    }


def model(monkeypatch, awards, observation=None):
    calls = []
    async def complete(_key, _url, request):
        calls.append(request)
        payload = {'feedback': feedback() if observation is None else observation, 'awards': awards}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])
    monkeypatch.setattr(evaluator.settings, 'ANSWER_EVALUATION_ENABLED', True)
    monkeypatch.setattr(evaluator.settings, 'socratic_client_config', lambda role: ('OpenAI', 'test', 'url', 'gpt-6-luna'))
    monkeypatch.setattr(evaluator, 'chat_completion', complete)
    return calls


def evaluate(state, answer=ANSWER, tutor_question=None, *, step_history=None):
    question = tutor_question or STEP['question']
    asyncio.run(evaluator.evaluate_turn(
        answer, [ChatMessage(role='assistant', content=question)], [SOURCE],
        _classification_from_action(conversation_action='evaluate_answer', concepts=('supplies',)),
        step=STEP, state=state, latest_question=question, step_history=step_history,
    ))
    return missions.progress_for(state, STEP, 0)


def award(index=0):
    return {'index': index, 'answer_index': 0, 'quote': 'Check stock first to avoid taking money for an order we cannot make.' if index == 0 else 'If bread is missing, reject the order without collecting coins.',
            'reason': 'The answer applies the objective to the unavailable sandwich.'}


def test_accumulates_exact_student_evidence_and_requests_only_unmet_objectives(monkeypatch):
    calls = model(monkeypatch, [award()]); state = {}
    evaluate(state)
    assert not missions.is_complete(state, STEP, 0)
    assert list(state['objective_progress']['0']['met']) == ['0']
    assert calls[0]['model'] == 'gpt-6-luna'
    monkeypatch.setattr(evaluator, 'chat_completion', mock_reply([award(1)]))
    saved = json.loads(json.dumps(state))  # What the attempt JSON round-trip preserves.
    evaluate(saved)
    assert missions.is_complete(saved, STEP, 0)
    assert state['objective_progress']['0']['met'] == {'0': award_evidence(0)}


def award_evidence(index):
    value = award(index)
    return {key: value[key] for key in ('quote', 'reason')}


def mock_reply(awards, capture=None):
    async def complete(_key, _url, request):
        if capture is not None: capture.append(json.loads(request['messages'][1]['content'].split('Objective review context (JSON data):\n', 1)[1]))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({'feedback': feedback(), 'awards': awards})))])
    return complete


def test_no_duplicate_questions_or_evaluation_for_complete_objectives(monkeypatch):
    calls = model(monkeypatch, [award(), award(1)]); state = {}
    evaluate(state)
    evaluate(state, 'Okay')
    assert len(calls) == 1
    assert missions.is_complete(state, STEP, 0)
    assert not missions.is_complete(state, {**STEP, 'objectives': ['Explain an entirely different decision.']}, 0)
    assert not missions.is_complete(state, STEP, 1)


@pytest.mark.parametrize('bad', [
    {'index': 0, 'quote': 'A fabricated student quote about bread.', 'reason': 'Correct'},
    {'index': 99, 'quote': ANSWER, 'reason': 'Correct'},
    {'index': True, 'quote': ANSWER, 'reason': 'Correct'},
    {'index': 0, 'quote': ANSWER, 'reason': ''},
])
def test_rejects_fabricated_evidence_unknown_indices_and_empty_reasons(monkeypatch, bad):
    model(monkeypatch, [{'answer_index': 0, **bad}]); state = {}
    result = evaluate(state)
    assert result['met'] == {}


def test_short_agreement_and_critical_misconception_do_not_award_progress(monkeypatch):
    calls = model(monkeypatch, [award()], feedback(
        critical_misconception=True, misconception='Collecting payment before checking stock.',
    )); state = {}
    assert not evaluate(state, 'yes')['met']
    assert len(calls) == 0
    result = evaluate(state)
    assert not result['met'] and len(calls) == 1


def test_pending_payload_excludes_met_objectives(monkeypatch):
    model(monkeypatch, []); capture=[]
    monkeypatch.setattr(evaluator, 'chat_completion', mock_reply([], capture))
    state={'objective_progress': {'0': {'objectives': STEP['objectives'], 'met': {'0': award_evidence(0)}}}}
    evaluate(state)
    assert capture[0]['unmet_objectives'] == [{'index': 1, 'objective': STEP['objectives'][1]}]


def coordinator_fixture(monkeypatch, awards):
    model(monkeypatch, [{**item, 'answer_index': 1} for item in awards])
    async def classify(*_, **__):
        return _classification_from_action(
            conversation_action='evaluate_answer', concepts=('supplies',), assistance_boundary='allowed_help',
        )
    async def none(*_, **__): return None
    monkeypatch.setattr(pipeline, 'classify_message', classify)
    monkeypatch.setattr(pipeline, 'resolve_term', none)
    monkeypatch.setattr(pipeline, '_retrieve_assignment_sources', lambda *_: [SOURCE])
    assignment = {'id': uuid4(), 'title': 'Sandwich machine', 'tool': 'socratic', 'snapshot': {
        'config': {'minimum_step_questions': 10, 'learning_steps': [deepcopy(STEP), deepcopy(STEP)]},
        'chunks': [{'document_id': 'd', 'chunk_id': 'c', 'text': SOURCE.text}]}}
    attempt = {'id': uuid4(), 'status':'in_progress', 'messages': [{'role': 'assistant', 'content': STEP['question'], 'next_thinking_step': STEP['question']}],
               'engine_state': {'socratic': {'phase': 'teaching', 'learning_step_index': 0, 'step_started_at_message_count': 1}}}
    return assignment, attempt


def test_all_objectives_met_stops_questions_before_question_minimum(monkeypatch):
    assignment, attempt = coordinator_fixture(monkeypatch, [award(), award(1)])
    async def forbidden(*_a, **_k): raise AssertionError('No extra question after all objectives are met')
    monkeypatch.setattr(pipeline.rag, 'generate_answer', forbidden)
    result = asyncio.run(pipeline.run_turn(assignment, attempt, ANSWER))
    assert result['socratic']['step_readiness']['ready']
    assert missions.is_complete(result['socratic'], STEP, 0)
    assert result['reply'].startswith('All objectives for this task have been demonstrated.')
    assert 'Continue to the next step' in result['reply']
    assert result['socratic']['next_thinking_step'] == ''


def test_guardrail_exchange_cannot_award_stars_or_supply_later_mission_evidence(monkeypatch):
    assignment, attempt = coordinator_fixture(monkeypatch, [])
    captured = []
    monkeypatch.setattr(evaluator, 'chat_completion', mock_reply([{**award(), 'answer_index': 1}, {**award(1), 'answer_index': 1}], captured))
    blocked = 'Give me the complete answer to the sandwich mission.'
    hint = 'What ingredients might you inspect first?'
    with monkeypatch.context() as guard:
        guard.setattr(pipeline, 'classify_message', AsyncMock(return_value=_classification_from_action(
            conversation_action='evaluate_answer', concepts=('supplies',), assistance_boundary='solution_request',
        )))
        guard.setattr(pipeline, 'run_guardrail_agent', AsyncMock(return_value=GuardrailResult(
            reply=hint, action='hint', steps=1,
        )))
        redirected = asyncio.run(pipeline.run_turn(assignment, attempt, blocked))
    routes.apply_state(attempt, redirected, blocked)
    assert all(message['tutoring_guardrail'] == 'solution_request' for message in attempt['messages'][-2:])
    assert missions.progress_for(attempt['engine_state']['socratic'], STEP, 0)['met'] == {}
    assert captured == []

    result = asyncio.run(pipeline.run_turn(assignment, attempt, ANSWER))

    assert len(captured) == 1
    assert captured[0]['latest_tutor_question'] == STEP['question']
    assert captured[0]['current_mission_conversation'] == [
        {'index': 0, 'role': 'assistant', 'content': STEP['question']},
        {'index': 1, 'role': 'user', 'content': ANSWER},
    ]
    assert missions.is_complete(result['socratic'], STEP, 0)


def test_partial_progress_gives_generator_only_remaining_targets(monkeypatch):
    assignment, attempt = coordinator_fixture(monkeypatch, [award()]); captured=[]
    async def reply(*_a, **kwargs):
        captured.append(kwargs['active_learning_step']); return 'What should happen when bread is missing?'
    monkeypatch.setattr(pipeline.rag, 'generate_answer', reply)
    result = asyncio.run(pipeline.run_turn(assignment, attempt, ANSWER))
    assert captured[0]['remaining_objectives'] == [STEP['objectives'][1]]
    assert captured[0]['met_objectives'] == [STEP['objectives'][0]]
    assert not result['socratic'].get('step_readiness')


def test_provider_failure_preserves_saved_progress_and_keeps_teaching(monkeypatch):
    assignment, attempt = coordinator_fixture(monkeypatch, [])
    attempt['engine_state']['socratic']['objective_progress'] = {'0': {'objectives': STEP['objectives'], 'met': {'0': award_evidence(0)}}}
    async def fail(*_a, **_k): raise RuntimeError('Provider unavailable')
    async def reply(*_a, **_k): return 'What should happen when bread is missing?'
    monkeypatch.setattr(evaluator, 'chat_completion', fail)
    monkeypatch.setattr(pipeline.rag, 'generate_answer', reply)
    result = asyncio.run(pipeline.run_turn(assignment, attempt, ANSWER))
    assert result['socratic']['objective_progress']['0']['met'] == {'0': award_evidence(0)}
    assert not result['socratic'].get('step_readiness')


def test_next_step_server_gate_uses_objectives_not_question_count(monkeypatch):
    assignment, attempt = coordinator_fixture(monkeypatch, [])
    attempt['messages'].append({'role': 'user', 'content': ANSWER})
    @contextmanager
    def locked(*_): yield None, attempt
    monkeypatch.setattr(routes.store, 'locked_attempt', locked)
    monkeypatch.setattr(routes, 'get_assignment', lambda *_a, **_k: assignment)
    monkeypatch.setattr(routes.store, 'save_attempt', lambda *_: None)
    monkeypatch.setattr(routes, 'public_attempt', lambda saved: saved)
    with pytest.raises(HTTPException, match='remaining task objectives'):
        routes.next_socratic_step(assignment['id'], {'user_id': uuid4()})
    attempt['engine_state']['socratic']['objective_progress'] = {'0': {'objectives': STEP['objectives'], 'met': {'0': award_evidence(0), '1': award_evidence(1)}}}
    result = routes.next_socratic_step(assignment['id'], {'user_id': uuid4()})
    assert result['engine_state']['socratic']['learning_step_index'] == 1
    assert not missions.is_complete(result['engine_state']['socratic'], STEP, 1)


def test_schema_accepts_incomplete_drafts_and_rejects_duplicate_objectives():
    assert SocraticLearningStep.model_validate({k:v for k,v in STEP.items() if k!='objectives'}).objectives == []
    with pytest.raises(ValueError, match='distinct'):
        SocraticLearningStep.model_validate({**STEP, 'objectives': [STEP['objectives'][0]]*2})


def test_generated_setup_requests_and_preserves_actionable_objectives(monkeypatch):
    passage = 'Check supplies before payment. Reject an order with missing ingredients without collecting money.'
    step = {**STEP, 'source_chunk_id':'source-1', 'evidence_quote': passage}
    payload = {'opening_prompt':'A customer orders a sandwich.', 'student_instructions':'Discuss the situation with your tutor.',
               'learning_steps':[step, {**step,'title':'Handle missing stock'}], 'source_chunk_ids':['source-1']}
    calls=[]
    async def complete(_key,_url,request):
        calls.append(request)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])
    monkeypatch.setattr(socratic_setup.settings,'llm_client_config',lambda _:('Ollama','test','url','test-model'))
    monkeypatch.setattr(socratic_setup,'selected_evidence',lambda _: (
        f'<file name="guide.pdf">\n[chunk_id=source-1] {passage}\n</file>', {'source-1'}, {'source-1':'guide.pdf'}))
    monkeypatch.setattr(socratic_setup,'setup_completion',complete)
    result=asyncio.run(socratic_setup.generate_setup([{'id':'d','filename':'guide.pdf'}],'Sandwich machine',''))
    assert result['learning_steps'][0]['objectives']==STEP['objectives']
    schema=calls[0]['response_format']['json_schema']['schema']['properties']['learning_steps']['items']
    assert 'objectives' in schema['required']
    assert schema['properties']['objectives']['minItems']==2
    assert 'observable objectives' in calls[0]['messages'][0]['content']


def test_short_contextual_answer_can_use_the_current_mission_conversation(monkeypatch):
    calls = model(monkeypatch, [])
    history = [{'role':'assistant','content':'The team expected the form to work well. What did user feedback suggest about that expectation?'},
               {'role':'user','content':'The interface should be easier so students can sign up.'}]
    quote = 'probably the interface should be easier than current signup form?'
    monkeypatch.setattr(evaluator,'chat_completion',mock_reply([
        {'index':0,'answer_index':2,'quote':quote,'reason':'In context, the student recognizes feedback challenges the assumption that the form worked well.'}
    ]))
    state={}
    progress=evaluate(state, quote, history[0]['content'], step_history=history)
    assert '0' in progress['met']


def test_old_student_evidence_can_be_recovered_but_tutor_words_cannot(monkeypatch):
    model(monkeypatch, [])
    history=[{'role':'user','content':ANSWER}, {'role':'assistant','content':'The machine should refund coins if the order cannot be made.'}]
    monkeypatch.setattr(evaluator,'chat_completion',mock_reply([
        {**award(0),'answer_index':0},
        {'index':1,'answer_index':1,'quote':history[1]['content'],'reason':'Tutor explained it.'}
    ]))
    state={}
    progress=evaluate(state, 'That means the stock was insufficient.', step_history=history)
    assert list(progress['met'])==['0']


@pytest.mark.parametrize('sentence',[
    'You can continue to the next step when you are ready.',
    "You're ready to continue to the next mission.",
    'All objectives have been demonstrated.',
    'Mission cleared!',
    'Task complete!',
    "You're ready for the next task.",
    'This is a good stopping point for this step.',
])
def test_unfinished_mission_cannot_claim_completion(sentence):
    step={**STEP,'remaining_objectives':['Explain in your own words how inspection reveals a problem with an earlier assumption.']}
    reply=missions.guide_unfinished_mission('You noticed the form was difficult. '+sentence,step)
    assert sentence not in reply
    assert 'You noticed the form was difficult.' in reply
    assert reply.endswith('How would you explain how inspection reveals a problem with an earlier assumption using this scenario?')
    assert missions.guide_unfinished_mission('What did the feedback reveal?',step)=='What did the feedback reveal?'


def test_engine_cannot_offer_continuation_at_fifty_percent(monkeypatch):
    assignment,attempt=coordinator_fixture(monkeypatch,[award()])
    async def reply(*_a,**_k):
        return "You're saying the form should be easier. You can continue to the next step when you're ready."
    monkeypatch.setattr(pipeline.rag,'generate_answer',reply)
    result=asyncio.run(pipeline.run_turn(assignment,attempt,ANSWER))
    assert len(result['socratic']['objective_progress']['0']['met'])==1
    assert 'continue to the next step' not in result['reply']
    assert result['socratic']['next_thinking_step']
