import { useEffect, useState } from "react";
import { api } from "./api";
import { GenerationStatus, Notice } from "./ui";
import "./pipeline-logs.css";

const stages = {
  course_message_classification: "Message classification",
  tutoring_guardrail_decision: "Guardrail review",
  socratic_turn: "Guide response",
  learning_completion: "Final feedback",
};
const label = name => stages[name] || name.replaceAll("_", " ");
const seconds = duration => (duration / 1000).toFixed(2) + "s";

export default function PipelineLogs() {
  const [assignments, setAssignments] = useState([]);
  const [selected, setSelected] = useState("");
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const [log, setLog] = useState(null);

  useEffect(() => {
    let active = true;
    api("/platform/assignments").then(items => {
      if (!active) return;
      const available = items.filter(item =>
        item.tool === "socratic" && item.status === "published" && item.can_manage && !item.purge_at
      );
      setAssignments(available);
      setSelected(available[0]?.id || "");
    }).catch(failure => {
      if (active) setError(failure.message);
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, []);

  async function run(event) {
    event.preventDefault();
    setError("");
    setLog(null);
    setRunning(true);
    try {
      setLog(await api("/platform/pipeline-logs/test", { method: "POST", body: { assignment_id: selected } }));
    } catch (failure) {
      setError(failure.message);
    } finally {
      setRunning(false);
    }
  }

  return <section className="pipeline-logs-page">
    <h1>Pipeline logs</h1>
    <p className="help">Run a sample turn to inspect the stages, model, and instructions sent by the Socratic Guide.</p>
    <Notice error={error} />
    {loading && <GenerationStatus title="Pipeline logs" message="Loading your assignments…" />}
    {!loading && !assignments.length && !error &&
      <p className="help">Publish a Socratic assignment in a course you teach to run a test.</p>}
    {!!assignments.length && <form className="panel pipeline-test-form" onSubmit={run}>
      <label>Published Socratic assignment
        <select value={selected} disabled={running} onChange={event => setSelected(event.target.value)}>
          {assignments.map(item => <option value={item.id} key={item.id}>
            {item.title}{item.course_title ? ` · ${item.course_title}` : ""}
          </option>)}
        </select>
      </label>
      <button type="submit" disabled={running}>{running ? "Running test…" : "Run test"}</button>
    </form>}
    {log && <PipelineTestResult log={log} />}
  </section>;
}

function PipelineTestResult({ log }) {
  return <section className="panel pipeline-test-result" aria-label="Pipeline test result">
    <h2>{log.assignment_title}</h2>
    <p className="help">Sample turn · {seconds(log.elapsed_ms)}</p>
    <p><strong>Sample message</strong> {log.sample_message}</p>
    <Notice error={log.error} />
    <div className="pipeline-log-details">
      <section aria-label="Pipeline stages">
        <h3>Pipeline stages</h3>
        <ol>{log.events.map(({ name, elapsed_ms }, index) =>
          <li key={index}><span>{label(name)}</span><time>{seconds(elapsed_ms)}</time></li>)}</ol>
      </section>
      <section aria-label="Chat model calls">
        <h3>Chat model calls</h3>
        {log.model_requests.length ? log.model_requests.map((entry, index) =>
          <details className="pipeline-model-call" key={index}>
            <summary><span>{label(entry.stage)}</span><code>{entry.model}</code></summary>
            {entry.reasoning_effort && <p className="help">Reasoning effort {entry.reasoning_effort}</p>}
            {entry.instructions.map((instruction, instructionIndex) => <section key={instructionIndex}>
              <h4>{instruction.role === "system" ? "System instructions" : "Developer instructions"}</h4>
              <pre>{instruction.text}</pre>
              {instruction.truncated && <p className="help">Showing the first 32,000 characters.</p>}
            </section>)}
          </details>) : <p className="help">This turn made no chat model calls.</p>}
      </section>
    </div>
    {log.reply && <section>
      <h3>Guide reply</h3>
      <p className="pipeline-reply">{log.reply}</p>
    </section>}
  </section>;
}
