import { useEffect, useId, useRef, useState } from "react";
import { api } from "./api";
import { Notice } from "./ui";
import "./instructor-assignment-list.css";

const ACTIONS = {
  publish: {
    label: "Publish",
    description: "Assigned students will be able to open this assignment in LearningLab.",
    notice: "Assignment published.",
  },
  unpublish: {
    label: "Move to draft",
    description: "Students will lose access until you publish again. Their existing work and the published assignment structure will be saved.",
    notice: "Assignment moved to draft.",
  },
  archive: {
    label: "Delete from LearningLab",
    description: "The assignment and its LearningLab submissions will move to the Bin for three days before permanent deletion. You can restore the assignment during that time. Any linked Canvas assignment stays in Canvas.",
    notice: "Assignment moved to the Bin.",
  },
  "delete-in-canvas": {
    label: "Delete in Canvas",
    description: "Canvas may immediately remove submissions and grades. The LearningLab copy will stay in the Bin for three days before permanent deletion.",
    notice: "Canvas assignment deleted. The LearningLab copy moved to the Bin.",
  },
  restore: {
    label: "Restore from Bin",
    description: "The assignment will return to its previous status. Students will regain access if it was published.",
    notice: "Assignment restored.",
  },
};

function AssignmentActionDialog({ assignment, action, onClose, onChanged }) {
  const dialog = useRef(null);
  const headingId = useId();
  const [token, setToken] = useState("");
  const [courseId, setCourseId] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const canvas = action === "delete-in-canvas";
  const needsCourseId = canvas && !assignment.canvas_course_id;
  const details = ACTIONS[action];

  useEffect(() => {
    const element = dialog.current;
    element.showModal();
    return () => element.close();
  }, []);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    let updated;
    try {
      updated = await api(`/platform/assignments/${assignment.id}/${action}`, {
        method: "POST",
        ...(canvas ? { body: {
          access_token: token,
          ...(needsCourseId ? { course_id: Number(courseId) } : {}),
        } } : {}),
      });
    } catch (cause) {
      setError(cause.message);
      setBusy(false);
      return;
    }
    onClose();
    onChanged?.(updated, details.notice);
  }

  return <dialog ref={dialog} className="assignment-action-dialog" aria-labelledby={headingId}
    onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}>
    <form onSubmit={submit}>
      <h2 id={headingId}>{details.label}</h2>
      <strong>{assignment.title}</strong>
      <p>{details.description}</p>
      {canvas && <fieldset disabled={busy}>
        <p className="help">Canvas assignment ID: {assignment.canvas_assignment_id}</p>
        {needsCourseId && <label>Canvas course ID (number after /courses/ in the Canvas URL)
          <input type="number" min="1" required value={courseId} onChange={event => setCourseId(event.target.value)} />
        </label>}
        <label>Instructor Canvas access token
          <input type="password" autoComplete="off" required minLength="10" value={token} onChange={event => setToken(event.target.value)} />
        </label>
        <label>Type DELETE to confirm
          <input required value={confirmation} onChange={event => setConfirmation(event.target.value)} />
        </label>
      </fieldset>}
      <Notice error={error} />
      <div className="assignment-action-dialog-buttons">
        <button type="button" className="secondary" disabled={busy} onClick={onClose} autoFocus>Cancel</button>
        <button type="submit" className={canvas || action === "archive" ? "assignment-action-danger" : undefined}
          disabled={busy || (canvas && (confirmation !== "DELETE" || token.length < 10 || (needsCourseId && !courseId)))}>
          {busy ? "Updating…" : canvas ? "Delete from Canvas" : details.label}
        </button>
      </div>
    </form>
  </dialog>;
}

export default function AssignmentActions({ assignment, disabled, onPublish, onChanged }) {
  const [action, setAction] = useState("");
  const select = useRef(null);
  const archived = assignment.status === "archived";
  const restorable = archived && assignment.purge_at && assignment.status_before_trash;
  if (!assignment.id || assignment.can_manage === false || (archived && !restorable)) return null;

  function close() {
    setAction("");
    requestAnimationFrame(() => select.current?.focus());
  }

  return <>
    <select className="assignment-action-select" ref={select} disabled={disabled || Boolean(action)}
      value="" aria-label={`Actions for ${assignment.title}`}
      onChange={event => {
        const choice = event.target.value;
        if (choice === "publish" && onPublish) onPublish();
        else setAction(choice);
      }}>
      <option value="" disabled>Actions</option>
      {assignment.status === "draft" && assignment.tool && <option value="publish">Publish</option>}
      {assignment.status === "published" && <option value="unpublish">Move to draft</option>}
      {restorable && <option value="restore">Restore from Bin</option>}
      {!archived && <option value="archive">Delete from LearningLab</option>}
      {!archived && assignment.canvas_assignment_id && <option value="delete-in-canvas">Delete in Canvas</option>}
    </select>
    {action && <AssignmentActionDialog assignment={assignment} action={action} onClose={close} onChanged={onChanged} />}
  </>;
}
