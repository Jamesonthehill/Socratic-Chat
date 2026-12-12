import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { api } from "./api";
import { Notice } from "./ui";
import MissionObjectivesEditor from "./MissionObjectivesEditor";

export default function PublishedSocraticSettings({ assignment, onSaved }) {
  const config = assignment.config || {};
  const [form, setForm] = useState(() => ({
    instructions: assignment.instructions || "",
    prompt: config.prompt || "",
    tutor_mode: config.tutor_mode === "javis" ? "jarvis" : config.tutor_mode || "socrates",
    learning_steps: (config.learning_steps?.length ? config.learning_steps : [{ title: "", goal: "", objectives: [], scenario: "", question: "" }]).map(({ title, goal, scenario, question, objectives }) => ({
      title, goal, objectives: objectives || [], scenario: scenario || "", question: question || "",
    })),
  }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(""), 4500);
    return () => window.clearTimeout(timer);
  }, [notice]);
  const steps = config.learning_steps || [];
  const hasPublishedPath = assignment.status === "published" || (assignment.status === "draft" && assignment.published_at);
  if (!hasPublishedPath || assignment.tool !== "socratic") return null;
  const paused = assignment.status === "draft";

  function updateStep(index, key, value) {
    setForm((current) => ({ ...current, learning_steps: current.learning_steps.map((step, position) =>
      position === index ? { ...step, [key]: value } : step),
    }));
  }

  async function save(event) {
    event.preventDefault();
    if (!form.learning_steps.length || form.learning_steps.some(step => !(step.objectives || []).some(objective => objective.trim()))) {
      setError("Add at least one learning objective to every task before saving.");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const updated = await api(`/platform/assignments/${assignment.id}/socratic-settings`, {
        method: "PATCH", body: form,
      });
      onSaved(updated);
      setNotice("Published settings saved. New chats use the updated opening; messages already sent stay as they were.");
    } catch (cause) {
      setError(cause.message);
    } finally {
      setBusy(false);
    }
  }

  return <section className="panel published-socratic-settings" aria-label="Published Socratic settings">
    {notice && createPortal(
      <div className="published-settings-toast" role="status">
        <span aria-hidden="true">✓</span>
        <div><strong>{paused ? "Draft settings saved" : "Published settings saved"}</strong><p>Your changes are ready.</p></div>
        <button type="button" className="quiet compact" aria-label="Dismiss save confirmation" onClick={() => setNotice("")}>×</button>
      </div>, document.body,
    )}
    <h2>{paused ? "Edit Socratic settings" : "Edit published Socratic settings"}</h2>
    <p className="help">Adjust the questions and scenes students will see next. Saved conversations and course-material references remain in place.</p>
    <Notice error={error} />
    <form onSubmit={save}>
      <fieldset disabled={busy}>
        <label>Guide style
          <select value={form.tutor_mode} onChange={(event) => setForm((current) => ({ ...current, tutor_mode: event.target.value }))}>
            <option value="socrates">Socrates — formal</option>
            <option value="jarvis">Jarvis — friendly and conversational</option>
          </select>
        </label>
        <label>Student instructions
          <textarea rows={4} maxLength={10000} value={form.instructions} onChange={(event) => setForm((current) => ({ ...current, instructions: event.target.value }))} />
        </label>
        <label>Opening question or prompt
          <textarea rows={3} maxLength={10000} value={form.prompt} onChange={(event) => setForm((current) => ({ ...current, prompt: event.target.value }))} />
          <small className="help">A revised opening appears when a student starts a new conversation. It does not rewrite messages already sent.</small>
        </label>
        <h3>Learning steps</h3>
        {!steps.length && <>
          <p className="help">Add tasks and learning objectives so students can continue this assignment.</p>
          <button type="button" className="secondary compact" disabled={form.learning_steps.length >= 10} onClick={() => setForm(current => ({ ...current,
            learning_steps: [...current.learning_steps, { title: "", goal: "", objectives: [], scenario: "", question: "" }],
          }))}>Add task</button>
        </>}
        {form.learning_steps.map((step, index) => <details key={index} className="published-socratic-step" open={!steps.length}>
          <summary>{index + 1}. {step.title}</summary>
          <label>Step title<input required minLength={3} maxLength={120} value={step.title} onChange={(event) => updateStep(index, "title", event.target.value)} /></label>
          <label>Learning goal<textarea required minLength={8} maxLength={500} rows={2} value={step.goal} onChange={(event) => updateStep(index, "goal", event.target.value)} /></label>
          <MissionObjectivesEditor objectives={step.objectives} disabled={busy}
            onChange={(objectives) => updateStep(index, "objectives", objectives)} />
          <p className="help">Changing objectives resets their demonstrated progress for this task. Previous chat messages remain saved.</p>
          <label>Source context students will see<textarea maxLength={700} rows={4} value={step.scenario} onChange={(event) => updateStep(index, "scenario", event.target.value)} /></label>
          <label>Question for this step<textarea maxLength={500} rows={2} value={step.question} onChange={(event) => updateStep(index, "question", event.target.value)} /></label>
          <p className="help">The cited course passage for this step stays the same.</p>
        </details>)}
        <button type="submit">{busy ? "Saving…" : paused ? "Save settings" : "Save published settings"}</button>
      </fieldset>
    </form>
  </section>;
}
