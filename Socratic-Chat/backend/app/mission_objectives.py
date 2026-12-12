"""Pure evidence validation and cumulative progress for Socratic task objectives."""
from __future__ import annotations

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class ObjectiveAward:
    index: int
    answer_index: int
    quote: str
    reason: str


AWARDS_SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "index": {"type": "integer"},
            "answer_index": {"type": "integer"},
            "quote": {"type": "string"},
            "reason": {"type": "string"},
        },
        "required": ["index", "answer_index", "quote", "reason"],
        "additionalProperties": False,
    },
}
# The instruction for the objective evaluation model. It is used to generate the prompt for the model. ✅
OBJECTIVE_INSTRUCTION = (
    "Evaluate only the unmet objectives of this current learning task. Review the student answers across "
    "this CURRENT task conversation, including the latest answer. Award an objective when those student "
    "answers demonstrate its meaning with relevant reasoning or application to the scenario, supported by "
    "course evidence. Do not award for agreement, keywords, a claim of understanding, an unrelated answer, "
    "a request for help, or repeating an explanation without applying it. Use tutor questions and the "
    "scenario to interpret short or tentative student replies; do not demand a standalone essay or penalize "
    "uncertain phrasing when the intended connection is clear. Students may build their reasoning across "
    "several answers. Only student messages can supply evidence; never credit a tutor's explanation as if "
    "the student said it. An answer can satisfy several objectives. For each award, return the objective "
    "index, answer_index of its supporting STUDENT message, an exact quote from that message, and a short "
    "reason connecting that quote to the objective. Award nothing when uncertain or when the answer "
    "contradicts the objective. Do not invent additional requirements."
)


def objectives_for(step):
    return [item.strip() for item in step.get('objectives', []) if isinstance(item, str) and item.strip()]


def progress_for(state, step, index):
    objectives = objectives_for(step)
    saved = (state.get('objective_progress') or {}).get(str(index), {})
    # Never carry credit across edited objectives or a different published task.
    if saved.get('objectives') != objectives:
        return {'objectives': objectives, 'met': {}}
    met = saved.get('met') or {}
    return {'objectives': objectives, 'met': {
        str(i): dict(met[str(i)]) for i in range(len(objectives))
        if isinstance(met.get(str(i)), dict) and met[str(i)].get('quote') and met[str(i)].get('reason')
    }}


def is_complete(state, step, index):
    progress = progress_for(state, step, index)
    return bool(progress['objectives']) and len(progress['met']) == len(progress['objectives'])


def is_nonanswer(answer):
    """Exclude standalone acknowledgements, self-reports and requests from evidence."""
    acknowledgement = ' '.join(answer.lower().replace('’', "'").split()).strip('.!? ')
    # Only a whole request is excluded. A student can ask for a hint and
    # explain an idea in the same message. This never changes the model's action.
    if re.fullmatch(
        r"(?:(?:i'm|i am|i feel) )?(?:still )?(?:not sure|unsure|confused|stuck|lost|no idea)(?: yet| now)?"
        r"|i (?:still )?(?:do not|don't|dont) (?:understand (?:this|that|it)(?: part| question)?"
        r"|know (?:what to say|how to (?:answer|respond|start)(?: this question)?))"
        r"|(?:i'm|i am) not sure how to (?:answer|respond|start)(?: this question)?"
        r"|(?:i (?:don't|do not|dont) know[,.!? ]+)?"
        r"(?:please )?(?:(?:can|could|would|will|may) (?:i|you) )?"
        r"(?:(?:give me |offer |have |i need |i want )?(?:a )?(?:hint|clue|nudge)"
        r"|rephrase (?:it|the question|your question)|make (?:it|the question) simpler)"
        r"|answer directly[: ,]+explain [^.!?]+",
        acknowledgement,
    ):
        return True
    if acknowledgement in {"yes", "no", "ok", "okay", "thanks", "thank you", "sounds good", "understood",
                           "i see", "makes sense", "all clear", "i don't know", "idk"} or re.fullmatch(
        r"(?:yes|yeah|ok|okay|thanks|thank you|understood)"
        r"(?:[,;:\s]+(?:yes|yeah|ok|okay|thanks|thank you|understood))*", acknowledgement,
    ):
        return True
    return bool(re.fullmatch(
        r"(?:(?:yes|yeah|ok|okay)[,;:\s]+)*"
        r"(?:i (?:(?:think|believe) i )?(?:(?:fully|completely|finally|now) )?"
        r"(?:understand|understood|get it|got it)"
        r"(?: (?:it|this|that|the explanation|the concept|the idea|the question|the topic))?"
        r"(?: (?:now|better|clearly))?"
        r"|got it(?: now)?"
        r"|(?:that|this|it|everything) (?:makes sense|is clear|helps)(?: (?:now|to me))*)"
        r"(?:[,;:\s]+(?:thanks|thank you))?",
        acknowledgement,
    ))


def objective_context(state, step, index, answer, tutor_question, sources, *, step_history=None):
    """Build the same indexed student evidence used by the saved objective ledger."""
    progress = progress_for(state, step, index)
    conversation = [
        {'index': i, 'role': message['role'], 'content': str(message.get('content') or '')[:12000]}
        for i, message in enumerate(step_history or [])
        if message.get('role') in {'user', 'assistant'} and not message.get('tutoring_guardrail')
    ]
    conversation.append({'index': len(step_history or []), 'role': 'user', 'content': answer})
    return {
        'goal': step.get('goal', ''), 'scenario': step.get('scenario', ''),
        'unmet_objectives': [
            {'index': i, 'objective': objective} for i, objective in enumerate(progress['objectives'])
            if str(i) not in progress['met']
        ],
        'latest_tutor_question': tutor_question,
        'latest_student_answer': answer,
        'current_mission_conversation': conversation,
        'course_evidence': [source.text[:1800] for source in sources[:4]],
    }


def validated_awards(raw, context, *, critical_misconception=False):
    """Accept only unmet objective indices and exact quotations from student turns."""
    if not isinstance(raw, list):
        raise ValueError('Objective evaluation did not return an awards list.')
    if critical_misconception:
        return ()
    allowed = {item['index'] for item in context['unmet_objectives']}
    evidence = {item['index']: item['content'] for item in context['current_mission_conversation']
                if item['role'] == 'user'}
    accepted = {}
    for award in raw:
        if not isinstance(award, dict) or set(award) != {'index', 'answer_index', 'quote', 'reason'}:
            continue
        index, evidence_index = award['index'], award['answer_index']
        quote, reason = award['quote'], award['reason']
        student_answer = evidence.get(evidence_index, '') if type(evidence_index) is int else ''
        if (type(index) is int and index in allowed and isinstance(quote, str) and isinstance(reason, str)
                and len(quote.strip()) >= 8 and ' '.join(quote.split()) in ' '.join(student_answer.split())
                and not is_nonanswer(student_answer) and reason.strip()):
            accepted[index] = ObjectiveAward(index, evidence_index, quote.strip()[:12000], reason.strip()[:500])
    return tuple(accepted.values())


def apply_awards(state, step, index, awards):
    """Apply already validated evidence without changing the persisted JSON layout."""
    progress = progress_for(state, step, index)
    if awards:
        for award in awards:
            progress['met'][str(award.index)] = {'quote': award.quote, 'reason': award.reason}
        state['objective_progress'] = {**state.get('objective_progress', {}), str(index): progress}
    return progress


def guide_unfinished_mission(answer, step):
    """The model cannot grant completion while the objective ledger is incomplete."""
    remaining = step.get('remaining_objectives') or []
    if not remaining:
        return answer
    completion = re.compile(
        r"\b(?:you (?:can|may)|you(?: are|['’]re) ready (?:to|for)|feel free to)[^.!?\n]*"
        r"\b(?:continu(?:e|ing)|next (?:step|mission|task)|finish|summari[sz]e)"
        r"|\b(?:continue|proceed|move (?:on )?to)[^.!?\n]*\bnext (?:step|mission|task)"
        r"|\b(?:all|every)[^.!?\n]*objectives?[^.!?\n]*(?:met|complete|demonstrated)"
        r"|\b(?:mission|task) (?:cleared|complete)|\bgood stopping point"
        r"|\bfinish (?:the |your )?conversation|\b(?:ready to|time to) summar[yi]",
        re.I,
    )
    parts = re.split(r'(?<=[.!?])\s+|\n+', answer)
    kept = [part for part in parts if not completion.search(part)]
    if len(kept) == len(parts):
        return answer
    clean = ' '.join(kept).strip()
    if '?' in clean:
        return clean
    target = remaining[0].strip().rstrip('.!?')
    target = re.sub(r'^(?:in your own words,?\s*)?(?:explain|describe)\s+(?:in your own words,?\s*)?', '', target, flags=re.I)
    question = (f'How would you explain {target[0].lower() + target[1:]} using this scenario?'
                if re.match(r'^(how|why|what|when|which)\b', target, re.I)
                else f'How would you {target[0].lower() + target[1:]}?')
    return (clean + '\n\n' + question).strip()
