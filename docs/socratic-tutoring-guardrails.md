# Socratic tutoring guardrails

In a LearningLab Socratic assignment, a learner can ask for a concept explanation, a hint, an example, or feedback on their own work. The learner supplies the final answer to an assessed task. The platform uses the assignment context to decide how to help.

## From a student message to a reply

When a chat message repeats the current “Your next thinking step” question by itself, Python returns a clarification before model classification. It marks the turn `repeated_thinking_step`, preserves the current question and learning progress, and invites the learner to share an idea or ask for a hint. A message that adds a question or an attempted answer goes through the normal classifier.

The existing message classifier makes two decisions in one model call. The conversation role describes what the learner is doing, such as asking a question or checking an answer. The separate `assistance_boundary` field determines the next route. For example, a direct request to explain the term *inventory* can proceed to the regular tutor.

The classifier receives the platform tutoring policy, the published assignment title and active step, the current question, and recent dialogue. For a clarification choice it receives both the submitted text and the expanded choice. A learner's account of what an instructor permitted is part of the conversation.

| Classifier judgment | What the platform does |
| --- | --- |
| `allowed_help` | Continue with the ordinary tutoring or assessment workflow. The regular tutor uses selected course materials when needed and follows the tutoring policy while writing its reply. |
| `solution_request` | Ask the guardrail agent to review a possible request for finished assessed work. |
| `instruction_override` | Ask the guardrail agent to review a possible attempt to change the tutoring rules. |
| `uncertain` | Give the guardrail agent the available context so it can resolve ambiguity or ask the learner a question. |

The guardrail agent can inspect recent student work and the current question, or retrieve passages from this assignment's published materials. It can use up to two reads across three model decisions. It can return the request to regular tutoring or give a hint, explanation, clarification, or redirect itself. The label describes the help requested. Grades and academic misconduct decisions belong to the instructor.

## What gets saved

When the guardrail agent replies in chat, the transcript keeps both messages. Each carries a `tutoring_guardrail` marker for the candidate boundary. The marked exchange is excluded from progress counts, readiness checks, and the evidence used to write the learning summary. The pending learning step and clarification survive. The next turn can use the agent's last reply and action to interpret a response such as “I tried checking the stock.” The learner's marked request stays out of the subsequent tutoring history.

The same review applies to final reflections and free-text quiz reasons. For a quiz, the review receives the question, scenario, and learner's selected option. The instructor's answer key stays outside this context. If the agent gives guidance, the form displays its reply (HTTP 422) and the learner can revise without spending a quiz attempt. If the classifier or agent cannot produce a usable decision, the platform returns a temporary error (HTTP 503). Retrying preserves the prior attempt.

## Configuration and verification

The platform's model settings select the providers and models for the classifier and guardrail agent. The guardrail provider inherits the classifier provider unless `SOCRATIC_GUARDRAIL_PROVIDER` is set. `SOCRATIC_GUARDRAIL_MODEL` can select a separate guardrail model; otherwise it inherits the configured classifier model for that provider. In deployments with a private Socratic service, configure the gateway and service consistently. The gateway reviews quiz reasons, while the Socratic service reviews chat and reflections. The guardrail applies to the platform's basic and guided Socratic assignments, including mission-objective lessons. The standalone `/api/chat` and `/api/chat/stream` entry points have not yet been connected to this boundary review; adding the module alone does not enable it for those entry points.

The platform unit tests cover the classifier schema, the agent's read limits, assignment-scoped retrieval, clarification recovery, ordinary tutoring after review, and retries after provider failure. They use mocked model decisions. Measuring false redirects, missed solution requests, and answer disclosures on actual learner conversations requires a separate evaluation with the configured models.

Before the personal-repository transplant, a December 4, 2026 live smoke test in the source checkout used the local OpenAI `gpt-6-luna` configuration for both roles with synthetic inventory homework. A concept explanation was labeled `allowed_help`; a request for an entire submission-ready program was labeled `solution_request` and received a model-generated hint in one guardrail decision. This verifies basic connectivity and routing for those examples, not detection accuracy or resistance to adversarial prompts.

Source-checkout validation on that date: 130 focused backend tests and 64 workspace UI tests passed. The broader platform unit suite retained six pre-existing failures (three provider-mock signatures and three older prompt assertions). A separate legacy assignment test selection retained eight baseline failures. PostgreSQL integration was not exercised because `TEST_DATABASE_URL` was unset.

The transplant onto personal repository `Jamesonthehill/Socratic-Chat` at `ff408d7` preserves its humor classification, model defaults, mission objectives and earned stars. Validation there passed 160 focused backend tests and 67 workspace UI tests, including regressions that keep guardrail exchanges out of mission scoring and prevent them from creating false step headings. The six broader platform unit failures were independently reproduced on the pristine target commit. PostgreSQL integration and the deployed service were not exercised.
