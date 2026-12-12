import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { GenerationStatus, Notice } from "./ui";
import "./pipeline-logs.css";

const STAGES = {
  course_message_classification: "Message classification",
  socratic_turn_evaluation: "Answer and objective evaluation",
  tutoring_guardrail_decision: "Guardrail review",
  socratic_turn: "Guide response",
  learning_completion: "Final feedback",
  mission_objective_evidence: "Objective evidence",
  guided_step_readiness: "Step readiness",
};
const STATUS = {
  complete: "Finished",
  attention: "Needs attention",
  in_progress: "In progress",
};
const SOURCE = {
  conversation: "Conversation",
  test: "Instructor test",
  reflection: "Reflection",
};
const label = (name) =>
  STAGES[name] || String(name || "Model request").replaceAll("_", " ");
const seconds = (value) =>
  `${(Math.max(0, Number(value) || 0) / 1000).toFixed(2)}s`;
const traceId = (trace) => trace.trace_id || trace.id;
const duration = (trace) => trace.duration_ms ?? trace.elapsed_ms;
const json = (value) => JSON.stringify(value, null, 2);
const timestamp = (value) =>
  value && !Number.isNaN(new Date(value).getTime())
    ? new Date(value).toLocaleString()
    : "Time unavailable";
const traceSource = (trace) =>
  trace.diagnostic ? "Instructor test" : SOURCE[trace.source] || "Conversation";
const failed = (event) =>
  /failed|error/.test(event.name) || Boolean(event.fields?.error_type);

export default function PipelineLogs() {
  const [traces, setTraces] = useState([]);
  const [selectedId, setSelectedId] = useState("");
  const [assignments, setAssignments] = useState([]);
  const [testAssignment, setTestAssignment] = useState("");
  const [assignmentFilter, setAssignmentFilter] = useState("");
  const [query, setQuery] = useState("");
  const [attentionOnly, setAttentionOnly] = useState(false);
  const [live, setLive] = useState(true);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [updated, setUpdated] = useState(null);
  const [error, setError] = useState("");
  const [warning, setWarning] = useState("");
  const [assignmentError, setAssignmentError] = useState("");
  const [testError, setTestError] = useState("");
  const [testing, setTesting] = useState(false);
  const mounted = useRef(false);
  const pending = useRef(false);
  const version = useRef(0);

  const refresh = useCallback(async () => {
    if (pending.current) return;
    pending.current = true;
    const requestVersion = ++version.current;
    setRefreshing(true);
    try {
      const result = await api("/platform/pipeline-logs?limit=100");
      if (!Array.isArray(result.traces))
        throw new Error("The server returned an invalid log response.");
      if (mounted.current && requestVersion === version.current) {
        setTraces(result.traces);
        setSelectedId((current) =>
          result.traces.some((trace) => traceId(trace) === current)
            ? current
            : traceId(result.traces[0] || {}) || "",
        );
        setUpdated(new Date());
        setWarning(result.warning || "");
        setError("");
      }
    } catch (failure) {
      if (mounted.current && requestVersion === version.current)
        setError(failure.message || "Pipeline logs are unavailable.");
    } finally {
      pending.current = false;
      if (mounted.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    refresh();
    api("/platform/assignments")
      .then((items) => {
        if (!mounted.current) return;
        const available = items.filter(
          (item) =>
            item.tool === "socratic" &&
            item.status === "published" &&
            item.can_manage &&
            !item.purge_at,
        );
        setAssignments(available);
        setTestAssignment(available[0]?.id || "");
      })
      .catch((failure) => {
        if (mounted.current)
          setAssignmentError(
            failure.message || "Test assignments are unavailable.",
          );
      });
    return () => {
      mounted.current = false;
    };
  }, [refresh]);

  useEffect(() => {
    if (!live) return undefined;
    const timer = window.setInterval(refresh, 5000);
    return () => window.clearInterval(timer);
  }, [live, refresh]);

  async function runTest(event) {
    event.preventDefault();
    if (!testAssignment || testing) return;
    setTesting(true);
    setTestError("");
    try {
      const trace = await api("/platform/pipeline-logs/test", {
        method: "POST",
        body: { assignment_id: testAssignment },
      });
      if (!traceId(trace))
        throw new Error("The test did not return a usable trace.");
      if (!mounted.current) return;
      version.current += 1;
      setTraces((current) =>
        [
          trace,
          ...current.filter((item) => traceId(item) !== traceId(trace)),
        ].slice(0, 100),
      );
      setSelectedId(traceId(trace));
      setAssignmentFilter("");
      setQuery("");
      setAttentionOnly(false);
      setUpdated(new Date());
    } catch (failure) {
      if (mounted.current)
        setTestError(failure.message || "The test could not run.");
    } finally {
      if (mounted.current) setTesting(false);
    }
  }

  const availableFilters = [
    ...new Map(
      traces.map((trace) => [trace.assignment_id, trace.assignment_title]),
    ).entries(),
  ];
  const search = query.trim().toLowerCase();
  const visible = traces.filter(
    (trace) =>
      (!assignmentFilter || trace.assignment_id === assignmentFilter) &&
      (!attentionOnly || trace.status === "attention") &&
      (!search ||
        json([
          traceId(trace),
          trace.assignment_title,
          trace.course_title,
          trace.source,
          ...(trace.events || []).map((event) => event.name),
          ...(trace.model_requests || []).map((request) => [
            request.stage,
            request.model,
          ]),
        ])
          .toLowerCase()
          .includes(search)),
  );
  const selected =
    visible.find((trace) => traceId(trace) === selectedId) || visible[0];
  const modelCount = new Set(
    traces
      .flatMap((trace) =>
        (trace.model_requests || []).map((request) => request.model),
      )
      .filter(Boolean),
  ).size;
  const attentionCount = traces.filter(
    (trace) => trace.status === "attention",
  ).length;

  return (
    <section className="pipeline-logs-page">
      <header className="pipeline-logs-heading">
        <div>
          <span className="pipeline-eyebrow">SOCRATIC WORKSPACE</span>
          <h1>Pipeline logs</h1>
          <p>
            Follow real conversations from the learner’s message to the Guide’s
            reply.
          </p>
        </div>
        <div className="pipeline-live-controls">
          <label className="pipeline-live-toggle">
            <input
              type="checkbox"
              checked={live}
              onChange={(event) => setLive(event.target.checked)}
            />
            <span
              className={
                live ? "pipeline-live-dot is-live" : "pipeline-live-dot"
              }
              aria-hidden="true"
            />
            Refresh every 5 seconds
          </label>
          <button
            type="button"
            className="secondary"
            disabled={refreshing}
            onClick={refresh}
          >
            {refreshing ? "Refreshing…" : "Refresh logs"}
          </button>
        </div>
      </header>
      <div className="pipeline-overview" aria-label="Log overview">
        <div>
          <span>Captured requests</span>
          <strong>
            {traces.length}
            <small> / 100</small>
          </strong>
        </div>
        <div>
          <span>Models observed</span>
          <strong>{modelCount}</strong>
        </div>
        <div className={attentionCount ? "has-attention" : ""}>
          <span>Needs attention</span>
          <strong>{attentionCount}</strong>
        </div>
      </div>
      <p className="pipeline-retention-note">
        Only courses you teach are shown. Logs are kept in memory for this
        server run; restarting the server clears them.
      </p>
      <Notice error={error} />
      <Notice>{warning}</Notice>
      {error && traces.length > 0 && (
        <p className="help">Showing the last available logs.</p>
      )}
      <form
        className="pipeline-test-form"
        onSubmit={runTest}
        aria-label="Isolated instructor test"
      >
        <div className="pipeline-test-description">
          <span className="pipeline-eyebrow">OPTIONAL TEST</span>
          <h2>Inspect a sample turn</h2>
          <p>
            Run the published assignment separately. No student attempt is
            changed.
          </p>
        </div>
        <div className="pipeline-test-actions">
          <label>
            Published Socratic assignment
            <select
              value={testAssignment}
              disabled={testing || !assignments.length}
              onChange={(event) => setTestAssignment(event.target.value)}
            >
              {!assignments.length && (
                <option value="">No available assignments</option>
              )}
              {assignments.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.title}
                  {item.course_title ? ` · ${item.course_title}` : ""}
                </option>
              ))}
            </select>
          </label>
          <button type="submit" disabled={!testAssignment || testing}>
            {testing ? "Running test…" : "Run test"}
          </button>
        </div>
      </form>
      {assignmentError && <Notice error={assignmentError} />}
      <Notice error={testError} />
      <div className="pipeline-log-filters">
        <label>
          Assignment
          <select
            value={assignmentFilter}
            onChange={(event) => setAssignmentFilter(event.target.value)}
          >
            <option value="">All assignments</option>
            {availableFilters.map(([id, title]) => (
              <option key={id} value={id}>
                {title}
              </option>
            ))}
          </select>
        </label>
        <label className="pipeline-search">
          Search logs
          <input
            type="search"
            value={query}
            placeholder="Request ID, assignment, model, or event"
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <label className="pipeline-attention-filter">
          <input
            type="checkbox"
            checked={attentionOnly}
            onChange={(event) => setAttentionOnly(event.target.checked)}
          />
          Needs attention only
        </label>
      </div>
      <div className="pipeline-results-meta" aria-live="polite">
        <span>
          {visible.length} {visible.length === 1 ? "request" : "requests"}
        </span>
        <span>
          {updated
            ? `Last refreshed ${updated.toLocaleTimeString()}`
            : "Waiting for logs"}
        </span>
      </div>
      {loading ? (
        <GenerationStatus
          title="Pipeline logs"
          message="Reading recent requests…"
        />
      ) : !selected ? (
        <section className="panel pipeline-log-empty">
          <span className="pipeline-empty-icon" aria-hidden="true">
            ≡
          </span>
          <h2>
            {traces.length
              ? "No matching requests"
              : "Ready for your first conversation"}
          </h2>
          <p>
            {traces.length
              ? "Adjust the filters to see more requests."
              : "Send a message in a Socratic assignment, or run an isolated test above. The pipeline will appear here."}
          </p>
        </section>
      ) : (
        <div className="pipeline-logs-layout">
          <aside className="pipeline-log-list" aria-label="Recent requests">
            {visible.map((trace) => (
              <button
                type="button"
                key={traceId(trace)}
                aria-pressed={traceId(selected) === traceId(trace)}
                className={`pipeline-request ${traceId(selected) === traceId(trace) ? "is-selected" : ""}`}
                onClick={() => setSelectedId(traceId(trace))}
              >
                <div className="pipeline-request-top">
                  <span className={`pipeline-status is-${trace.status}`}>
                    {STATUS[trace.status] || trace.status}
                  </span>
                  <span className="pipeline-request-duration">
                    {seconds(duration(trace))}
                  </span>
                </div>
                <strong>
                  {trace.assignment_title || "Socratic assignment"}
                </strong>
                <span className="pipeline-request-source">
                  {traceSource(trace)}
                  {trace.step_index != null
                    ? ` · Step ${trace.step_index + 1}`
                    : ""}
                </span>
                <time>{timestamp(trace.started_at)}</time>
                <code>{String(traceId(trace)).slice(0, 12)}</code>
              </button>
            ))}
          </aside>
          <TraceDetails key={traceId(selected)} trace={selected} />
        </div>
      )}
    </section>
  );
}

function TraceDetails({ trace }) {
  const [copied, setCopied] = useState("");
  const models = [
    ...new Set(
      (trace.model_requests || [])
        .map((request) => request.model)
        .filter(Boolean),
    ),
  ];
  async function copyLog() {
    try {
      await navigator.clipboard.writeText(json(trace));
      setCopied("Log copied.");
    } catch {
      setCopied("Could not copy the log. Please try again.");
    }
  }
  return (
    <section className="panel pipeline-log-detail" aria-label="Request details">
      <header className="pipeline-detail-heading">
        <div>
          <span className="pipeline-eyebrow">{traceSource(trace)}</span>
          <h2>{trace.assignment_title || "Socratic assignment"}</h2>
          <p>
            {trace.course_title}
            {trace.step_index != null ? ` · Step ${trace.step_index + 1}` : ""}
          </p>
        </div>
        <button type="button" className="secondary" onClick={copyLog}>
          Copy log
        </button>
      </header>
      <div className="pipeline-detail-meta">
        <span className={`pipeline-status is-${trace.status}`}>
          {STATUS[trace.status] || trace.status}
        </span>
        <time>{timestamp(trace.started_at)}</time>
        <span>{seconds(duration(trace))}</span>
      </div>
      <p className="pipeline-request-id">
        Request <code>{traceId(trace)}</code>
      </p>
      <div className="pipeline-models">
        {models.map((model) => (
          <span key={model}>{model}</span>
        ))}
      </div>
      {copied && (
        <p role="status" className="pipeline-copy-status">
          {copied}
        </p>
      )}
      {trace.diagnostic && (
        <p className="help">
          Isolated instructor test. No student work was saved.
        </p>
      )}
      <Notice
        error={
          typeof trace.error === "string"
            ? trace.error
            : trace.error?.message || trace.error?.type
        }
      />
      {trace.status === "attention" && !trace.error && (
        <Notice>
          A pipeline stage reported an error. Inspect its events and model calls
          below.
        </Notice>
      )}
      <section
        className="pipeline-decisions"
        aria-label="Applied pipeline decisions"
      >
        <div className="pipeline-section-title">
          <h3>Applied pipeline decisions</h3>
          <span>Validated by the backend</span>
        </div>
        {(trace.decisions || []).length ? (
          trace.decisions.map((decision, index) => (
            <details key={index} className="pipeline-decision" open>
              <summary>{label(decision.name)}</summary>
              <pre>{json(decision.data)}</pre>
            </details>
          ))
        ) : (
          <p className="help">
            No applied decisions were recorded for this request.
          </p>
        )}
      </section>
      <section aria-label="Pipeline stages" className="pipeline-stage-section">
        <div className="pipeline-section-title">
          <h3>Pipeline stages</h3>
          <span>{(trace.events || []).length} events</span>
        </div>
        {(trace.events || []).length ? (
          <ol className="pipeline-event-list">
            {trace.events.map((event, index) => (
              <li key={index} className={failed(event) ? "has-error" : ""}>
                <div className="pipeline-event-heading">
                  <strong>{label(event.name)}</strong>
                  <time>+{seconds(event.elapsed_ms)}</time>
                </div>
                {event.fields && Object.keys(event.fields).length > 0 && (
                  <div className="pipeline-event-fields">
                    {Object.entries(event.fields).map(([key, value]) => (
                      <span key={key}>
                        <span>{label(key)}</span>
                        <code>
                          {typeof value === "object"
                            ? json(value)
                            : String(value)}
                        </code>
                      </span>
                    ))}
                  </div>
                )}
              </li>
            ))}
          </ol>
        ) : (
          <p className="help">No stage events have been recorded yet.</p>
        )}
      </section>
      <section className="pipeline-model-section" aria-label="Chat model calls">
        <div className="pipeline-section-title">
          <h3>Chat model calls</h3>
          <span>{(trace.model_requests || []).length} calls</span>
        </div>
        <p className="help">
          Prompts and model outputs are shown separately from the validated
          decisions above.
        </p>
        {(trace.model_requests || []).length ? (
          trace.model_requests.map((entry, index) => (
            <ModelCall key={entry.id || index} entry={entry} index={index} />
          ))
        ) : (
          <p className="help">
            This request made no captured chat model calls.
          </p>
        )}
      </section>
      {trace.reply && (
        <section className="pipeline-guide-reply">
          <h3>Guide reply</h3>
          <p>{trace.reply}</p>
        </section>
      )}
    </section>
  );
}

function ModelCall({ entry, index }) {
  const hasOutput = entry.output != null || entry.parsed_output != null;
  return (
    <details
      className={`pipeline-model-call ${entry.error ? "has-error" : ""}`}
    >
      <summary>
        <span className="pipeline-call-number">{index + 1}</span>
        <span className="pipeline-call-title">
          {label(entry.stage)}
          <code>{entry.model || "Model unavailable"}</code>
        </span>
        <span className="pipeline-call-state">
          {entry.error ? "Failed" : hasOutput ? "Captured" : "In progress"}
          {entry.duration_ms != null ? ` · ${seconds(entry.duration_ms)}` : ""}
        </span>
      </summary>
      <div className="pipeline-model-body">
        {entry.reasoning_effort && (
          <p className="help">Reasoning effort: {entry.reasoning_effort}</p>
        )}
        {entry.error && (
          <Notice
            error={`${entry.error.type || "Model request failed"}${entry.error.status_code ? ` · HTTP ${entry.error.status_code}` : ""}`}
          />
        )}
        <h4>Prompt instructions</h4>
        {(entry.instructions || []).length ? (
          entry.instructions.map((instruction, instructionIndex) => (
            <section className="pipeline-prompt" key={instructionIndex}>
              <span className="pipeline-role-label">
                {instruction.role === "system"
                  ? "System instructions"
                  : "Developer instructions"}
              </span>
              <pre>{instruction.text}</pre>
              {instruction.truncated && (
                <p className="help">
                  Instruction truncated at the capture limit.
                </p>
              )}
            </section>
          ))
        ) : (
          <p className="help">
            No system or developer instructions were captured.
          </p>
        )}
        {!!entry.messages?.length && (
          <details className="pipeline-message-data">
            <summary>Input messages ({entry.messages.length})</summary>
            {entry.messages.map((message, messageIndex) => (
              <section key={messageIndex}>
                <span className="pipeline-role-label">
                  {label(message.role)}
                </span>
                <pre>
                  {typeof message.content === "string"
                    ? message.content
                    : json(message.content)}
                </pre>
                {message.truncated && (
                  <p className="help">
                    Message truncated at the capture limit.
                  </p>
                )}
              </section>
            ))}
          </details>
        )}
        <section className="pipeline-model-output">
          <h4>Model output</h4>
          {entry.parsed_output != null && (
            <div>
              <span className="pipeline-role-label">
                Parsed model JSON · before backend validation
              </span>
              <pre>{json(entry.parsed_output)}</pre>
            </div>
          )}
          {entry.output != null && (
            <details
              className="pipeline-raw-response"
              open={entry.parsed_output == null}
            >
              <summary>Raw model response</summary>
              <pre>{entry.output}</pre>
            </details>
          )}
          {!hasOutput && (
            <p className="help">
              {entry.error
                ? "No output was returned for this call."
                : "Waiting for the model response…"}
            </p>
          )}
        </section>
        {entry.usage && Object.keys(entry.usage).length > 0 && (
          <details className="pipeline-message-data">
            <summary>Token usage</summary>
            <pre>{json(entry.usage)}</pre>
          </details>
        )}
      </div>
    </details>
  );
}
