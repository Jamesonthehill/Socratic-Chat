# ClubALL learning platform

A course-scoped instructor assignment studio and student workspace using the LearningLab design. Activity choices are **Socratic Chat**, **Reflections**, **Self Directed Learning**, **Debate**, and **AIducate** (draft only). See [UI rework and service setup](docs/platform-ui-rework.md) for the current flow, dependencies, and verification limits.

## Run with Docker

```bash
cp .env.example .env
# Edit .env: set independent AUTH_SESSION_SECRET and PLATFORM_SERVICE_TOKEN values,
# and the model-provider keys needed by the tools you use.
docker compose up --build
```

Open **http://localhost:8000**. Login and account setup use the existing Socratic authentication flow, then redirect to `/platform/`.

Compose starts the public platform gateway plus private Socratic, Reflections, and SDL services. The gateway keeps authentication, assignment state, and the shared frontend. Each learning engine receives token-protected internal requests and uses `DOCKER_DATABASE_URL` for PostgreSQL/pgvector. Only the platform exposes a host port. The `isolated-db` profile supplies an optional local PostgreSQL service; it is not enabled by default.

## Socratic backend ownership

The execution order now lives in
[`socratic_pipeline.py`](Socratic-Chat/backend/app/socratic_pipeline.py):
classify and screen → retrieve published evidence → evaluate once → finish the
current task or generate a reply. `answer_evaluation.evaluate_turn()` returns both
qualitative feedback and objective evidence from one model request.
`teaching_policy.py` supplies shared instructions for support, explanations,
answer feedback, claim verification, and side questions.

Only objective-based assignment chat is supported. General chat, opening-only
activities, multiple-choice checks, and objective-free readiness evaluation are
retired. Existing transcripts and summaries remain readable. Instructors can add
objectives in **Edit settings**, including a first task for older Basic activities.
Progress requires validated student evidence; a question count or old ready flag
cannot unlock a task.

The private worker is `app.socratic_service:app`; it calls the coordinator directly.
`platform_app/engines.py` handles shared service transport and tool dispatch.
Authentication, assignment access, attempt locking, and persistence stay in the
common platform. Socratic setup, objective evidence, timing, summaries, source
maps, and Pipeline logs live in `Socratic-Chat/backend/app/`. Its supporting modules
are grouped by purpose:

- `instructor/`: assignment preparation and objective review.
- `materials/`: document text extraction and chunking.
- `storage/`: database access and compatibility with older shared RAG tables.
- `monitoring/`: progress events, task metrics, reporting, and Pipeline logs.

The conversation coordinator, classifier, retrieval/generation, teaching policy,
and evaluation modules remain directly in `app/`, alongside the service entry
points, authentication, schemas, model client, and settings. These package moves
do not change API URLs, database schema names, or teaching behavior. Reflections
and SDL retain their existing engine paths.

See the [Socratic backend guide](Socratic-Chat/README.md) for the file map,
request flow, and verification commands.

## Personal Render and domain deployment

The root `render.yaml` creates the public platform plus separate Socratic,
Reflections, and Self Directed Learning services and a generated internal service token. It does
not provision a Render database. Set the same Supabase PostgreSQL `DATABASE_URL`
privately in the Render dashboard for all four services; do not put the URL or
password in this repository. Render shares `PLATFORM_SERVICE_TOKEN` across the
services. In Render, create a Blueprint from this repository and enter the
prompted model-provider and LTI secrets. The personal Blueprint starts with
open/password authentication; add `GOOGLE_CLIENT_ID` and change `AUTH_MODE` to
`school_google` only when Google OAuth is configured. Before switching an
existing deployment, migrate any Render-only records you need to keep.

After `https://cluball-platform-personal.onrender.com/health` responds
successfully, manually run the **Connect personal domain to ClubALL** GitHub
Actions workflow. It replaces the previous GitHub Pages artifact with a redirect
from `https://jamesonthehill.com/Socratic-Chat/` to the deployed platform. The
workflow is intentionally manual so an unavailable Render service cannot replace
the working site.

Set a valid provider key for embeddings, lesson generation and live replies. Reflections may download its existing embedding model on the first milestone request. See the [setup guide](docs/platform-ui-rework.md) before applying the shared RAG migration to an existing deployment.

## Instructor Assignment Copilot

The copilot is shared across **Socratic Chat**, **Reflections**, **Self Directed Learning** and **Debate**. Reflections was the first implementation slice; the [platform-wide plan](PLAN.md) remains the product scope. AIducate stays unavailable until its runtime contract is finalized.

Select indexed course materials and describe a learning outcome in **Assignment Copilot**. Leave the activity unselected to receive a recommendation, or select an activity to constrain the proposal. **Prepare proposal** previews the activity, objectives, settings, rationale, warnings and retrieved excerpts. Apply the complete proposal or individual fields, request a revision, or dismiss it. Applied values remain editable; saving and publishing use the existing instructor controls. Milestone CSV stays in the form and is never transmitted or overwritten. SDL lesson, diagnostic and practice generation still requires **Review activity**.

OpenAI is the default provider (`gpt-4.1-mini`). Set `OPENAI_API_KEY` on the
server, or a dedicated `PLATFORM_AGENT_API_KEY`. When migrating, remove old
`PLATFORM_AGENT_BASE_URL`, `PLATFORM_AGENT_API_BASE_URL`, `PLATFORM_AGENT_API_KEY`
and `PLATFORM_AGENT_MODEL` overrides and set `PLATFORM_AGENT_PROVIDER=openai`.
Restart the gateway. No local model server or tunnel is required. Instructor
requests and selected course excerpts go to the configured provider.

For optional local hosting, install [Ollama](https://docs.ollama.com/quickstart), then run:

```sh
OLLAMA_CONTEXT_LENGTH=16384 ollama serve
# In another terminal (downloads the model on first use):
ollama pull qwen3.5:9b-q4_K_M
```

The shared capability registry needs a larger context than a 4,096-token server
default. Use at least 16,384 tokens for this workflow. If Ollama already runs as
an app/service, create an alias that reuses the installed Qwen weights:

```sh
ollama create courselab-copilot -f scripts/ollama-copilot.Modelfile
```

Then set `PLATFORM_AGENT_MODEL=courselab-copilot` instead of the base tag below.
This is Ollama's documented [model context configuration](https://docs.ollama.com/api/openai-compatibility#setting-the-local-context-size);
the OpenAI-compatible request cannot set context size itself.

Set these values in the gateway's private `.env` and restart the gateway:

```dotenv
PLATFORM_AGENT_PROVIDER=ollama
PLATFORM_AGENT_BASE_URL=http://127.0.0.1:11434/v1
PLATFORM_AGENT_API_KEY=ollama
PLATFORM_AGENT_MODEL=qwen3.5:9b-q4_K_M
PLATFORM_AGENT_TIMEOUT_SECONDS=60
PLATFORM_AGENT_MAX_TOOL_TURNS=6
PLATFORM_AGENT_MAX_TOOL_CALLS=8
```

For a Docker gateway with Ollama on the host, use
`http://host.docker.internal:11434/v1` for host access.
The model must support tool calling through Ollama's
[OpenAI-compatible API](https://docs.ollama.com/api/openai-compatibility).
Set the model or base URL to an empty value to disable authoring. An unavailable
or slow model produces an error in the panel; manual configuration remains
available. Failures never automatically switch providers.

`PLATFORM_AGENT_BASE_URL` takes precedence over the legacy `PLATFORM_AGENT_API_BASE_URL` alias. Authoring settings are independent of student providers. Optional `SOCRATIC_LLM_PROVIDER`, `REFLECTIONS_TUTOR_LLM_PROVIDER` (and planner/evaluator equivalents), `SDL_LLM_PROVIDER` and `DEBATE_LLM_PROVIDER` overrides let each engine choose its own supported provider. Empty overrides preserve existing defaults and legacy Reflections role settings. SDL currently supports its existing OpenAI/Groq/demo modes. Student conversations may use external providers. Material search uses the
existing shared RAG service and embedding provider; local authoring inference
does not make the entire retrieval pipeline offline. A hosted gateway needs a
reachable institution-hosted compatible endpoint, not a localhost URL pointing
to an instructor's computer. This change does not provision Ollama on Render.

See [verification and manual steps](docs/assignment-copilot-verification.md) for current evidence, remaining gates, and the review/apply/save flow.

## Socratic questioning pipeline

Socratic assignments use the same end-to-end teaching pipeline as the standalone Socratic Chat application:

1. Classify the learner's intent, target concept, dialogue state, and requested action.
2. Retrieve relevant passages with dense embeddings and PostgreSQL full-text search.
3. Evaluate substantive learner answers against the retrieved course evidence.
4. Track per-concept evidence and move learners through emerging, developing, verification-ready, and mastered states.
5. Select a Socratic strategy and disclosure level based on the learner's current understanding and prior turns.
6. Generate and validate one grounded response, or produce a safe pause/close transition.
7. Record privacy-safe stage logs for diagnosis without logging raw learner messages by default.

Publishing an assignment stores an immutable copy of the selected document chunks and their embeddings. Later document edits or deletions therefore do not change an already-published assignment. PostgreSQL uses the `pgvector` image because document ingestion and hybrid retrieval require the vector extension.

## Accounts and courses

- For an institutional deployment, use `AUTH_MODE=school_google`, configure `GOOGLE_CLIENT_ID`, allowed domains and the application origin, and set `ADMIN_EMAILS`. Existing Google verification, instructor approvals, and optional GitHub linking are preserved.
- With `AUTH_MODE=open`, register local accounts at `/`. When
  `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, and `GITHUB_CALLBACK_URL` are
  configured, the same login form also offers GitHub authentication using a
  verified GitHub email; it requests no repository access. Registration
  produces student accounts. To bootstrap a professor/admin, use the explicit
  database administration command below after registering:

```bash
docker compose exec platform python scripts/set_role.py professor@example.edu instructor
```

For a local Python installation, use `.venv/bin/python scripts/set_role.py professor@example.edu instructor` instead.

Course context is supplied by the Canvas launch (`?course=<platform-course-UUID>`). For local testing only, set `PLATFORM_LOCAL_COURSE_CODE` to an existing course code; approved membership is still required. There is no course picker or course-management landing in this interface.

## Professor workflow

1. Open **All assignments** and select **Create New Activity**.
2. Enter the activity title, due date and description.
3. Select indexed course documents, upload new documents, or use both.
4. Choose one of the five activity types and configure its settings below.
5. Save a draft, review the activity, or publish. SDL review generates its lesson and exposes quiz questions, answers, examples and practice rubrics.
6. Reopen a draft to continue editing; open a published activity to see **At a glance** and assignment details. **Detailed Insights** opens the Analytics placeholder.

### Import from Canvas

The Socratic Chat professor dashboard can create a draft from an assignment visible
to your Canvas account. Set `CANVAS_API_ORIGIN` to the same Canvas origin used by
`LTI_CANVAS_ISSUER`.

1. In your Canvas instance, open **Account → Settings → Approved Integrations**
   and create a current access
   token. If **Add New Access Token** is unavailable, request API access through
   your Canvas administrator; the institution controls whether personal tokens
   are enabled.
2. Open **Socratic Chat** in the professor dashboard and select the destination
   ClubALL course. If it does not exist yet, select the Canvas class and create
   its corresponding ClubALL course from the import panel.
3. Under **Import from Canvas**, choose the chatbot students will
   use, paste the token, select an active Canvas course, and select one of the
   assignments visible to that account.
4. Import the assignment as a draft, review the copied title, instructions, due
   date, and assigned chatbot, configure the selected learning experience, choose
   recipients, and publish.

Canvas import uses read-only requests and is restricted to
`${CANVAS_API_ORIGIN}/api/v1`. The separate **Delete in Canvas** action
requires an explicit instructor confirmation and uses Canvas's assignment
deletion endpoint. The access token is held in browser
memory only for the current page and sent to the ClubALL backend only for the
requested Canvas operation. It is not written to PostgreSQL, browser storage,
application logs, assignment configuration, or source files. Importing copies a
point-in-time assignment draft; later Canvas edits are not synchronized.

### Add ClubALL from Canvas Course Settings (LTI 1.1)

LTI 1.1 opens the full ClubALL platform using a signed Canvas identity and course
role. Configure `LTI_PUBLIC_BASE_URL`, `LTI_CANVAS_ISSUER`,
`LTI11_CONSUMER_KEY`, and `LTI11_SHARED_SECRET`, then install through
**Settings → Apps → View App Configurations → + App → By URL** using
`https://YOUR_CLUBALL_HOST/api/lti/canvas-config.xml`.

See [the LTI 1.1 setup guide](docs/canvas-lti11.md) for deployment, credentials,
installation, and verification. An instructor must launch first to create the
linked private course. Students then enter the shared ClubALL assignment
workflow. LTI 1.1 requires no Canvas Developer Key or personal API token.

Canvas assignment launches can automatically create a linked Socratic draft with
`LTI_AUTO_CREATE_ASSIGNMENTS=true` (default). The instructor opens the External
Tool assignment first, configures its materials, and publishes it; students then
open the same linked LearningLab activity from Canvas. Course-navigation launches
only open the course. See [assignment launch setup](docs/canvas-lti11.md#automatically-link-a-canvas-assignment)
for the assignment URL and existing-installation custom fields. This does not
automatically copy attachments/rubrics or return grades.

The personal-token importer above and the LTI integration serve different
purposes. The importer copies existing Canvas assignments into ClubALL. LTI lets
Canvas users open ClubALL from course navigation with a signed Canvas identity
and course context, without entering another password or pasting an API token.

ClubALL must be available at a stable public HTTPS origin. `localhost` cannot be
used for an institutional Canvas installation.

Published settings are immutable. Socratic snapshots the selected indexed document content; Reflections creates a private assignment module; Tutor stores a complete topic snapshot. Editing or deleting source materials does not alter published work. **Duplicate as draft** creates a new editable assignment; **Archive** removes student access while retaining results for the professor.

The progress view lists each recipient's status and available results. A
whole-course assignment can be published before any students enroll. Its
recipients are the approved students enrolled **at publication time**, so later
manual enrollments are not added automatically. A verified LTI student launch
does add that student to already-published whole-course assignments for the
linked Canvas course. Revoking enrollment immediately removes assignment
access. Due dates are informational; late work remains allowed.

## Student workflow

The student dashboard stacks **New**, **In progress**, **Completed**, and **All assignments** sections. Icon-only controls switch between cards and the compact list, remembering the browser's preference. Students open the instructor-assigned chat without choosing its configuration.

- Socratic uses the selected, frozen course chunks and its existing questioning pipeline.
- Debate uses the configured scenario and live AI provider, optional frozen course evidence, staged argument challenges, and a required final reflection before submission.
- SDL opens inside the platform and resumes the existing adaptive lesson, including study, diagnostic questions, practice and reflection. Its workflow remains owned by the SDL service; it does not use the common Debate attempt table.
- Reflections retains its existing student UI and private backend adapter.
- AIducate supports draft storage only.

For Reflections, **Start assignment** (or **Resume assignment** / **View reflection results**) opens the original Reflections student interface in a new tab. The tab uses the signed-in platform account and published assignment settings automatically, including the topic chat, timer, evaluation, or milestone reflection and similar experiences. Returning to the assignment tab refreshes its progress. Build the platform frontend to bundle both interfaces; no separate Reflections frontend server is needed. The private Reflections backend and its configured model provider must still be running.

## Local development

Python 3.12, Node 22+, and PostgreSQL are suitable for this workspace. The gateway and each learning engine run in separate Python processes. Socratic uses a private service on port 8003, Reflections uses 8002, and SDL uses 8100.

The repository-root `.python-version` pins Python 3.12 for native deployments
such as Render. Keep the Render service root at the repository root when
deploying the unified platform; its build command is
`pip install -r requirements.txt && cd platform_frontend && npm ci && npm run build`,
and its start command is
`python -m uvicorn platform_app.main:app --host 0.0.0.0 --port ${PORT:-10000}`.
The root `render.yaml` records these settings for Blueprint deployments. For an
existing manually configured Render service, copy these commands into
**Settings → Build & Deploy**; do not use Render's placeholder
`gunicorn your_application.wsgi` command because ClubALL is a FastAPI ASGI
application. Enter the command without surrounding quotation marks. The
`platform_app` module is available only when Render's **Root Directory** is
blank (the repository root), not `Socratic-Chat/backend`.

### Render Blueprint (recommended)

Use the root `render.yaml` for the complete public platform plus token-protected Reflections
and SDL free web services. See [the Blueprint deployment guide](docs/render-blueprint.md)
for required secrets, free-tier limits, existing-service migration, and validation.
The manual instructions below describe the older public Reflections setup.

### Reflections on Render

The platform service alone cannot generate sub-topics or run Reflections
assignments. Deploy the separate `cluball-reflections` web service defined in
`render.yaml`, with its **Root Directory** blank. It installs
`reflections-app/backend/requirements.txt` and starts the backend from that
directory to avoid colliding with Socratic's Python `app` package.

For an existing manual deployment:

1. Create a Python web service from this repository. Build command:
   `pip install -r reflections-app/backend/requirements.txt`. Start command:
   `cd reflections-app/backend && python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000}`.
   Set its health check to `/health`.
2. Copy the platform's `DATABASE_URL` and `PLATFORM_SERVICE_TOKEN` into the
   Reflections service. Both services must use the same values. Set
   `PLATFORM_DB_SCHEMA=platform` and `REFLECTIONS_DB_SCHEMA=reflections_app`.
   Deploy the platform first so its shared database tables exist.
3. Configure `LLM_PROVIDER=groq`, `GROQ_API_KEY`, and
   `GROQ_MODEL=openai/gpt-oss-120b` on the Reflections service, or configure the
   provider and matching key/model for your chosen provider.
4. Set `REFLECTIONS_URL` on the platform to the Reflections service's actual
   public HTTPS URL from Render (without `/health`), then redeploy the platform.
   Free Render web services cannot receive private network requests, so use
   the public URL. The service token protects backend requests.
5. Confirm the Reflections `/health` returns `{"status":"ok"}`, then sign in
   as a professor and retry **Generate sub-topics**.

The error “The reflections engine is unavailable. Please retry shortly.”
means the platform encountered a transport error or an invalid JSON response
from this backend. Check `REFLECTIONS_URL` and the Reflections startup logs;
the default `127.0.0.1:8002` only works with the local multi-process runner.
Separate AI key errors indicate that the backend was reached but its provider
credentials need attention. Blueprint deployments share the database URL and
service token automatically; supply `REFLECTIONS_URL` and `GROQ_API_KEY`
when creating the Blueprint.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt

python3.12 -m venv reflections-app/.venv
reflections-app/.venv/bin/python -m pip install -r reflections-app/backend/requirements.txt

cd platform_frontend
npm ci
npm run build
cd ..

cp .env.example .env
# Create the two databases and configure their URLs/secrets/provider keys in .env.
REFLECTIONS_PYTHON="$PWD/reflections-app/.venv/bin/python" \
  .venv/bin/python scripts/run_local.py
```

Open http://127.0.0.1:8000. The runner starts the gateway on 8000, Socratic on 8003, Reflections on 8002, and SDL on 8100. All engine services bind to loopback. Stopping it stops all four. Install dependencies first and use absolute paths for the optional interpreter overrides.

### Local Socratic Pipeline logs

With the platform frontend built and the local PostgreSQL preview initialized, run:

```bash
bash run-local.sh --pipeline-logs
```

If the local Python environment and PostgreSQL data live in another checkout,
set `LOCAL_PREVIEW_DIR` to its absolute path before running the command. The
launcher reads the current checkout's model settings and uses the other
checkout's auth secrets only if needed.

Sign in as a professor and open [Pipeline logs](http://127.0.0.1:8000/platform/professor/logs)
to follow live Socratic assignment conversations. The dashboard refreshes every
five seconds and supports assignment, request, model, and error filtering. Expand
a model call to inspect its redacted prompt messages, response, structured output,
and the validated decisions applied by Python. The isolated sample test remains
available without saving student work.

Capture happens inside the private Socratic service. The gateway exposes logs only
for courses where the viewer currently has approved instructor membership. Logs
stay in process memory, retain up to 100 recent requests, and clear on restart.
They are not written to student attempts, trace files, or the database. This
optional diagnostics mode remains disabled unless the local launcher enables it.

### Docker Compose

The Compose deployment starts the platform gateway, Socratic, Reflections, and SDL using the PostgreSQL/pgvector database configured in `DOCKER_DATABASE_URL`:

```bash
docker compose -f compose.yaml up --build
```

The gateway is available at http://127.0.0.1:8000. The containerized services use `DOCKER_DATABASE_URL` from `.env` to reach the host database on port 5434 and `host.docker.internal` to reach Ollama running on the host at port 11434. This means native and Docker runs share accounts, courses, documents, and evaluations. Stop the stack with:

```bash
docker compose -f compose.yaml down
```

To remove the Docker database and other persisted service data as well, use `docker compose -f compose.yaml down -v`.

The isolated PostgreSQL service remains available only for explicit experiments with `docker compose --profile isolated-db ...`; it is not used by the main Docker deployment.

For frontend iteration with shared authentication, run `npm run build -- --watch` in `platform_frontend` and refresh the gateway page after changes. This keeps login and the UI on one origin. The optional Vite development server proxies API requests, but using it on another port requires a same-origin login proxy because browser sessions are stored per origin.

## Structure and integration boundaries

```text
platform_app/             Shared assignment API, authorization, engine adapters
  migrations/            Versioned platform schema migrations
platform_frontend/       Shared React UI and separate tool configuration screens
Socratic-Chat/            Existing identity, courses, documents, RAG engine
reflections-app/          Existing reflection graphs, analytics and recommendations
self-directed-learning/   SDL engine, shared ingestion pipeline and embedded lesson UI
scripts/                 Local runner, role bootstrap, database initialization
platform_tests/          Assignment integration tests
compose.yaml             One public origin and private learning services
```

The shared backend reuses Socratic's authentication and course APIs. PostgreSQL is divided into explicit namespaces:

- `platform`: shared identity, course, enrollment, assignment, recipient, and attempt tables. Every table ends in `_platform`.
- `socratic_chat`: Socratic conversations, messages, progress, assessments, files, and document chunks. Every table ends in `_socratic_chat`; user and course foreign keys point into `platform`.
- `reflections_app`: reflection modules, configurations, conversations, analytics, and LangGraph checkpoints. Every table ends in `_reflections_app`; new platform sessions reference `platform.users_platform` and `platform.courses_platform` directly. The legacy student table remains only to preserve historical standalone Reflections sessions.

Platform, Socratic Chat, Reflections, and SDL use the single PostgreSQL connection in `DATABASE_URL`; their schemas isolate service-owned data. Configure `PLATFORM_DB_SCHEMA`, `SOCRATIC_DB_SCHEMA`, `SHARED_RAG_DB_SCHEMA`, `SELF_DIRECTED_LEARNING_DB_SCHEMA`, and `REFLECTIONS_DB_SCHEMA` when using non-default schema names. The bundled PostgreSQL container is available only through the optional `isolated-db` Compose profile; the default Docker stack uses the host database configured by `DOCKER_DATABASE_URL`.

The browser calls `/api/platform/...`; the gateway chooses the appropriate engine and derives student/session identity from the signed account session. Internal service calls require `X-Platform-Service`, using the common `PLATFORM_SERVICE_TOKEN`. Internal endpoints are unavailable without a token, even in standalone mode. Public platform APIs reject the old `X-User-Id` shortcut.

Platform migrations run once on gateway startup under a database migration lock. Existing Socratic accounts/courses can be reused by setting `DATABASE_URL` to their database. Existing reflection modules and tutor topic files remain available in their original applications; they are not automatically converted into assignments or matched to student identities. Import a topic or configure a new assignment for the shared platform. This avoids guessing recipients or publishing historical content.

## Verification

The PostgreSQL tests create and drop uniquely named schemas. Set `TEST_DATABASE_URL` to an available development/test database whose user can create schemas. They do not alter existing application tables and do not call paid model APIs.

```bash
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/postgres \
  .venv/bin/python -m pytest platform_tests -q

# Run each engine suite separately to avoid their conflicting `app` module names.
# Install pytest and httpx in the corresponding virtual environments first.
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/postgres \
  reflections-app/.venv/bin/python -m pytest reflections-app/backend/tests -q
PYTHONPATH=Socratic-Chat/backend .venv/bin/python -m pytest Socratic-Chat/backend/tests -q

cd platform_frontend
npm test
npm run build
```

Tests cover assignment ownership and visibility, publication rollback, frozen content, recipient/enrollment rules, start races, message retry deduplication, completion, service authentication, engine restart recovery, tool selection, student routing, and frontend failure/retry behavior. Model calls are simulated in engine tests; live provider quality and deployment-specific Google sign-in require configured credentials.

### Reflections provider configuration

If Reflections reports a missing or invalid AI provider key, update `GROQ_API_KEY` or `OPENAI_API_KEY` (matching `LLM_PROVIDER` and any role overrides) in the **root `.env`**. Root Docker Compose does not load `reflections-app/backend/.env`; configure the corresponding `GROQ_MODEL` or `OPENAI_MODEL` in the root file too. Apply environment changes with `docker compose up -d --force-recreate reflections` rather than `docker compose restart`, then retry the assignment. Existing checkpointed sessions are retained.

### Optional local embeddings

The example Socratic configuration selects OpenAI with `SOCRATIC_MODEL=gpt-6-luna`.
Provider and role overrides in the deployment environment take precedence; other
chatbots keep their own provider settings. Local embeddings are optional and do
not require changing the Socratic chat provider.

For local Qwen embeddings, set `EMBEDDING_PROVIDER=ollama`,
`EMBEDDING_MODEL=qwen3-embedding:0.6b`, and `EMBEDDING_DIMENSIONS=1024` for both
document ingestion and retrieval queries. Run `ollama pull qwen3-embedding:0.6b`
and keep Ollama running. A native server uses
`OLLAMA_API_BASE_URL=http://127.0.0.1:11434/v1`; Docker uses
`http://host.docker.internal:11434/v1`.

An empty chunk table can adopt the configured vector dimensions on startup.
A nonempty table with different dimensions is left intact and startup stops with
a reindexing error. Hybrid search filters by embedding model. Published snapshots
retain their evidence; incompatible old vectors use keyword matching rather than
cross-model cosine similarity. `scripts/reindex_course_documents.py --course-id
COURSE_UUID` reindexes stored files without duplicating uploads or publishing
assignments.

### Socratic assignment teaching pipeline

`Socratic-Chat/backend/app/socratic_pipeline.py` coordinates an objective-guided
assignment turn. The first classification request asks the model for:

- `conversation_action`: `continue`, `give_support`, `evaluate_answer`,
  `verify_understanding`, `complete`, or `change_topic`.
- `target_concepts`, one `retrieval_query`, `retrieval_subqueries` (empty for simple questions), and `subtopic_request`.
- `assistance_boundary` when the assistance check is enabled: `allowed_help`,
  `solution_request`, `instruction_override`, or `uncertain`.

These are JSON fields, not separate SQL columns. Python validates them, applies
the assistance boundary, and retrieves evidence from the published assignment
snapshot. `verify_understanding` covers both a learner's claim and a bare
self-report; a self-report alone cannot earn objective credit. Historical
`direct` and `verify_claim` actions normalize at compatibility boundaries.

Eligible student answers use one joint evaluation request for qualitative
feedback and evidence of unmet objectives. Accepted awards must quote actual
student writing. There is no numeric correctness/completeness grade, score of 80,
fixed question count, or learning-path time cap that grants completion. The
student advances after the objective ledger is complete and writes a final
reflection before submitting.

`teaching_policy.py` supplies shared and action-specific instructions. `rag.py`
combines these with the retrieved passages, recent conversation, and task context
to generate the reply. The shared platform saves the messages, objective ledger,
and returned learning state in `assignment_attempts_platform`. Historical
assessment tables remain readable but are not the current progress mechanism.

See [the Socratic backend guide](Socratic-Chat/README.md) for the current file map,
request flow, and verification commands.

### Instructor materials and assignment setup

Choose the course's indexed documents, then generate and review an editable setup
with explicit objectives for every task. Instructor routes, setup generation, and
document-objective extraction live in `Socratic-Chat/backend/app/instructor/`.
Publishing freezes the selected passages into the assignment snapshot. New
assignments use those documents as the factual boundary; approved-keyword scope
checks and the former keyword-preparation confirmation workflow are retired.

Older drafts can still be opened and edited. Retired question-count and time-cap
settings are ignored when accepting those drafts and omitted from current
configuration responses. Previously saved transcripts, ratings, source snapshots,
and objective evidence are preserved.
