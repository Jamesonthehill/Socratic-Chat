# Socratic backend

This backend supports published assignments with explicit learning objectives.
The common platform provides accounts, courses, assignment access, and storage;
the Socratic backend provides teaching decisions and grounded replies.

## Run locally

From the repository root, configure `.env` using the root `.env.example`, then:

```bash
bash run-local.sh --pipeline-logs
```

Open `http://127.0.0.1:8000/platform/`. Pipeline logs require an instructor account
and the logs flag. They show the actual model requests, responses, and validated
classification values. The private worker is `app.socratic_service:app` on the
runner's configured internal port; students use the platform gateway.

The example configuration selects OpenAI and `SOCRATIC_MODEL=gpt-6-luna`.
Role-specific overrides in the deployment environment take precedence. Embeddings
use `text-embedding-3-small`; this refactor does not change providers or add a
fallback provider.

## One student turn

1. `platform_frontend/src/StudentWorkspace.jsx` sends the message through `api.js`
   to `POST /api/platform/assignments/{id}/messages/stream`.
2. `platform_app/routes.py` authenticates the learner, locks the attempt, and
   dispatches through `platform_app/engines.py`. The adapter chooses local
   execution or the token-protected private worker.
3. `app/socratic_service.py` calls `app/socratic_pipeline.run_turn()` directly.
   The coordinator loads the active task and saved conversation, classifies the
   message, and screens the assistance boundary. Blocked turns preserve learning
   state and stay out of subsequent teaching history.
4. Term resolution and hybrid retrieval find evidence only in the instructor's
   published document snapshot. A side question saves the original task so the
   learner can return using **Back**.
5. For an eligible answer or claim, `answer_evaluation.evaluate_turn()` makes
   **one model request** for qualitative feedback and cumulative objective
   evidence. Python validates exact student quotations before updating the ledger.
   Hints, agreement, and side questions do not earn progress. Invalid evaluation
   output or provider failure preserves previous progress.
6. If every objective is demonstrated, Python offers Continue or final summary;
   the learner chooses when to proceed. Otherwise, `rag.generate_answer()` uses
   `teaching_policy.py`, the selected action, evidence, dialogue, task, and feedback
   to write the next reply. A retrieval retry is limited to one additional search.
7. The platform saves the reply, evidence, and returned state. Final reflection
   receives its own summary feedback before submission.

The classifier now selects six teaching actions: `continue`, `give_support`,
`evaluate_answer`, `verify_understanding`, `complete`, and `change_topic`.
`verify_understanding` covers both checking a learner's own claim and asking for
a demonstration after a bare self-report. Only substantive student reasoning is
eligible for evaluation; saying "I understand now" cannot award progress. Saved
`verify_claim` actions normalize to `verify_understanding`.
The former `direct` action is merged into `give_support`, which
covers hints, clarification, requested explanations, and course logistics.
The model selects the action and side-question flag. After schema validation,
Python keeps those choices and cleans the model's concept labels. A standalone
session command like `pause` takes precedence. Assignment turns still require
the model's assistance-boundary check, including for session commands.

Course questions about deadlines or submissions use the same `give_support`
action and `requesting_support` status as other help requests. Support
leaves the lesson topic intact and skips evaluation. The per-task question
counter applies the same rules to all support requests. A student can also
submit reasoning alongside a question. When the model selects evaluation,
the evaluator checks for an answer or claim before awarding progress.
Historical saved `direct` actions and `administrative_request` statuses
normalize to `give_support` and `requesting_support`, respectively.
Assistance boundaries remain independent of the teaching action.

The classifier supplies one main `retrieval_query` and up to three
`retrieval_subqueries` for distinct parts of a compound question. A single
information need gets an empty list. The separate
`subtopic_request` flag keeps supporting side questions connected to the
original task; it is independent of search-query generation.

The classifier request contains `conversation_action`, `target_concepts`,
`retrieval_query`, `retrieval_subqueries`, and `subtopic_request`; guarded calls also require
`assistance_boundary`. These are model JSON fields, not newly added database
columns. Python adds the current dialogue status and source after validation.
Retired role, confidence, score, clarification-option, and mastery metadata are
not part of the current classifier object. Explicit request clarification and
assistance-boundary handling remain separate from those retired fields.

Retired `minimum_step_questions`, `learning_path_minutes`, and
`learning_path_time_limit_seconds` settings are ignored in older drafts and are
not emitted by the current API. Task completion depends on objective evidence.
Per-step elapsed-time charts and difficulty ratings still use their saved
activity records; elapsed clock time includes breaks.

## File map

Student-turn processing starts at `backend/app/socratic_pipeline.py`. Supporting
modules are grouped in `instructor/`, `materials/`, `storage/`, and `monitoring/`.
The coordinator imports these helpers when needed; a folder does not represent a
separate running service or an additional model call. The service entry points,
authentication, schemas, model client, and settings remain directly in `app/`.
API URLs and database schema names are unchanged.

| File in `backend/app/` | Responsibility |
| --- | --- |
| `socratic_pipeline.py` | Coordinates task opening, one turn, reflection, and completion. Start here to follow execution. |
| `classifier.py` | Uses one structured model response to choose the next action, assistance boundary, concepts, and a main search query. |
| `answer_evaluation.py` | One joint evaluation of latest-answer feedback and objective evidence; no numeric grading. |
| `mission_objectives.py` | Pure objective context, quote validation, and saved progress ledger; no separate model call. |
| `teaching_policy.py` | Shared teaching instructions and action-specific clauses; no model call. |
| `rag.py` | Retrieves evidence, builds the generation request, and validates/repairs the reply. |
| `tutoring_guardrails.py` | Assistance policy, advisory rule signal, and conditional guardrail agent. |
| `term_resolution.py` | Recovers likely misspellings using course terms and context. |
| `instructor/socratic_setup.py` | Generates editable assignment tasks from instructor-selected materials. |
| `instructor/objective_extraction.py` | Extracts document objectives and suggests keywords for instructor review. |
| `instructor/objectives.py` | Instructor setup-generation and objective-review/editing API routes. |
| `materials/chunking.py` | Splits course documents into structured passages for indexing and retrieval. |
| `materials/office_documents.py` | Extracts text from Word and PowerPoint course materials. |
| `storage/db.py` | Database initialization and access for users, courses, materials, chunks, and document objectives. |
| `storage/shared_rag_store.py` | Adopts older RAG tables into the shared database namespace during initialization. |
| `monitoring/chat_progress.py` | Forwards progress events to the current request stream. |
| `monitoring/pipeline_diagnostics.py`, `monitoring/pipeline_logs.py` | Captures and exposes instructor-authorized debugging traces. |
| `monitoring/step_metrics.py`, `monitoring/learning_journey.py` | Activity measurements and submission analysis. |
| `socratic_service.py` | Token-protected HTTP adapter for the private worker. |
| `main.py`, `auth.py` | Core application endpoints and login-session checks. |
| `llm_client.py`, `settings.py`, `schemas.py` | Provider transport, environment configuration, and request/response structures. |

## Retired workflows and saved data

General-chat endpoints (`/api/chat`, `/api/chat/stream`, `/api/public/socratic`,
`/api/chat/sample-answer`) and old option-based step-check routes return HTTP410.
Opening-only generation is also retired. Existing assignment chat requires at
least one explicit objective in every task. A legacy Basic or objective-free
assignment returns an actionable HTTP409 until an instructor updates **Edit
settings**. A new publish with missing objectives returns HTTP422.

Existing conversations, completion summaries, and objective-ledger JSON are kept.
No database migration or deletion is required. Compatibility schemas remain for
reading saved data, and `storage/shared_rag_store.py` retains older database initialization
compatibility. Old numeric assessment fields do not become new grading criteria.

## Retrieval

Hybrid retrieval ranks passages using semantic similarity and lexical evidence,
then applies a relevance filter. Assignment searches stay inside the published
snapshot. The tutor uses up to two distinct subqueries that share terms with
the student's message or the main query. These apply only to the current turn.
Including the main query, spelling correction, and topic search, the tutor runs
at most four initial searches. It merges, deduplicates, and reranks their
results to retain at most four passages.

The Guide can request one additional focused search when the first evidence is
insufficient. New passages get space even when the first search already returned
four results. Unsupported factual requests receive a course-evidence boundary
reply; clarification of the Guide's own earlier wording can use the conversation.
Retrieval scores are ranking signals, not proof of student understanding.

## Verification

Provider-free regressions cover joint-evaluation parity with captured expected
outputs, exact student evidence, cumulative progress, critical misconceptions,
malformed/provider failures, side-question return, guardrail isolation, transport,
and instructor access. These are deterministic tests, not a live model quality
benchmark. Database integration tests use a disposable PostgreSQL database and
never need real provider keys.

From the repository root:

```bash
PYTHONPATH=Socratic-Chat/backend:. .venv/bin/python -m pytest platform_unit_tests Socratic-Chat/backend/tests tests
cd platform_frontend
npm test
npm run build
```
