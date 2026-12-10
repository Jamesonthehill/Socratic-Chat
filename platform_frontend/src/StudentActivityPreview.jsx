import { lazy, Suspense, useEffect, useState } from "react";
import { api, date, TOOLS } from "./api";
import { TutorMessage } from "./LessonPreview";
import { Notice } from "./ui";
const StudentWorkspace = lazy(() => import("./StudentWorkspace"));

function SocraticStudentPreview({ item }) {
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState("");
  const [reset, setReset] = useState(0);
  useEffect(() => {
    let active = true;
    setPreview(null); setError("");
    api(`/platform/assignments/${item.id}/student-preview`)
      .then(value => { if (active) setPreview(value); })
      .catch(failure => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [item.id]);
  return <section id="student-activity-preview" className="student-workspace-preview" aria-label="Student-view preview">
    <div className="student-workspace-preview-note"><p>Student preview · Read only. No student work is saved.</p>
      <button type="button" className="secondary compact" disabled={!preview} onClick={() => setReset(value => value + 1)}>Reset preview</button></div>
    {error ? <Notice error={error} /> : preview
      ? <Suspense fallback={<p role="status">Opening student workspace…</p>}><StudentWorkspace key={`${item.id}-${reset}`} preview={preview} /></Suspense>
      : <p role="status">Opening student workspace…</p>}
  </section>;
}

function openingFor(item) {
  const config = item.student_config || item.config || {};
  if (item.tool === "socratic") {
    const firstStep = config.learning_steps?.[0];
    return {
      label: firstStep ? `Step 1: ${firstStep.title}` : "Socratic Guide",
      scenario: firstStep?.scenario || "",
      question: firstStep?.question || config.prompt || "The guide will open with a question based on the selected materials.",
    };
  }
  if (item.tool === "debate") return {
    label: "Debate scenario",
    scenario: config.scenario || "",
    question: config.opening_prompt || "What position would you take, and why?",
  };
  if (item.tool === "reflections") return {
    label: "Reflection prompt",
    scenario: "",
    question: config.milestone_prompt || config.sub_topics?.[0] || "Your reflection prompt will appear here.",
  };
  if (item.tool === "self-directed-learning") return {
    label: "Prerequisites",
    scenario: "",
    question: config.learning_plan?.prerequisite_message || config.prompt || config.learning_plan?.title || "Your prepared lesson will appear here.",
  };
  return { label: "Activity instructions", scenario: "", question: config.prompt || item.instructions || "" };
}

export function StudentActivityPreview({ item, files = [] }) {
  const [started, setStarted] = useState(false);
  const config = item.student_config || item.config || {};
  const opening = openingFor(item);
  const isSdl = item.tool === "self-directed-learning";
  if (item.tool === "socratic") return <SocraticStudentPreview item={item} />;
  return (
    <section id="student-activity-preview" className="student-activity-preview" aria-label="Student-view preview">
      <p className="context">Student-view preview · read only</p>
      <h2>{item.title}</h2>
      <p className="help">This preview does not start a student attempt or generate an AI reply. Wording may vary in the live activity.</p>
      <div className="student-preview-meta">
        <span>{TOOLS[item.tool]?.name || "Activity"}</span>
        <span>Due {date(item.due_at)}</span>
      </div>
      <div className="student-preview-layout">
        <aside className="student-preview-assignment">
          <h3>Your assignment</h3>
          <p>{item.instructions || "Your instructor has not added separate instructions."}</p>
          {files.length > 0 && <><h4>Course materials</h4><ul>{files.map(file => <li key={file.file_id}>{file.filename}</li>)}</ul></>}
          {config.learning_steps?.length > 0 && <>
            <h4>Your learning path</h4>
            <ol>{config.learning_steps.map((step, index) => <li key={`${step.title}-${index}`}>{step.title}</li>)}</ol>
          </>}
        </aside>
        <div className="student-preview-chat">
          <h3>{TOOLS[item.tool]?.name || "Activity"}</h3>
          {started ? <>
            {isSdl ? (
              <div className="sdl-teaching-ui sdl-student-ui">
                <div className="platform-sdl">
                  <div className="sdl-learning-workspace sdl-review-content">
                    <div className="lesson-chat"><TutorMessage>{opening.question}</TutorMessage></div>
                  </div>
                </div>
              </div>
            ) : <div className="student-preview-message">
              <strong>{opening.label}</strong>
              {opening.scenario && <p>{opening.scenario}</p>}
              <p>{opening.question}</p>
            </div>}
            <label htmlFor="student-preview-reply">Your response</label>
            <textarea id="student-preview-reply" rows={3} disabled placeholder="Students write their response here" />
            <button type="button" className="secondary" onClick={() => setStarted(false)}>Reset preview</button>
          </> : <>
            <p>Ready when you are. Your professor’s settings are already loaded.</p>
            <button type="button" onClick={() => setStarted(true)}>Preview start</button>
          </>}
        </div>
      </div>
    </section>
  );
}
