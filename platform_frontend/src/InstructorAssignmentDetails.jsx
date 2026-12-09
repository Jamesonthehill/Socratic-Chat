import { Fragment } from "react";
import { date, TOOLS } from "./api";
import "./instructor-assignment-details.css";

export default function InstructorAssignmentDetails({ assignment, assignedStudents, files }) {
  const { due_at: dueAt, instructions, tool } = assignment;
  const config = assignment.config ?? {};
  const activity = TOOLS[tool];
  const focus = config.scenario || config.prompt;
  const topics = [
    ["Sub-questions", config.custom_questions],
    ["Reflection topics", config.sub_topics],
    ["Learning objectives", config.learning_plan?.objectives?.map(objective => objective.title)],
  ];

  return <section className="instructor-assignment-details" aria-labelledby="assignment-details-title">
    <header className="instructor-details-heading">
      <h2 id="assignment-details-title">Assignment details</h2>
      <dl className="instructor-details-metadata">
        <div>
          <dt>Assigned chat</dt>
          <dd className="instructor-details-tool">
            {activity && <span aria-hidden="true" className="instructor-details-tool-mark">{activity.short}</span>}
            {activity?.name || tool}
          </dd>
        </div>
        <div>
          <dt>Due date</dt>
          <dd>{dueAt ? <time dateTime={dueAt}>{date(dueAt)}</time> : "No due date"}</dd>
        </div>
        <div>
          <dt>Audience</dt>
          <dd>{assignedStudents} assigned {assignedStudents === 1 ? "student" : "students"}</dd>
        </div>
      </dl>
    </header>

    <div className="instructor-details-layout">
      <div className="instructor-details-content">
        <section>
          <h3>Description</h3>
          <p>{instructions || "No additional instructions."}</p>
        </section>
        {focus && <section className="instructor-details-focus">
          <h3>{tool === "debate" ? "Debate scenario" : "Learning focus"}</h3>
          <p>{focus}</p>
        </section>}
        {topics.filter(([, entries]) => entries?.length).map(([heading, entries]) => <section key={heading}>
          <h3>{heading}</h3>
          <ul>{entries.map((entry, index) => <li key={index}>{entry}</li>)}</ul>
        </section>)}
      </div>

      <section className="instructor-details-materials" aria-labelledby="instructor-materials-title">
        <div className="instructor-materials-heading">
          <h3 id="instructor-materials-title">Course materials</h3>
          {files?.length > 0 && <span>{files.length} {files.length === 1 ? "file" : "files"}</span>}
        </div>
        {files === null ? <p role="status">Loading course materials…</p>
          : files.length ? <ul>
            {files.map(file => {
              const extension = file.filename.match(/\.([a-z\d]{1,8})$/i)?.[1];
              return <li key={file.file_id}>
                <span className="instructor-material-type" aria-hidden="true">{extension || "File"}</span>
                <div>
                  <strong>{file.filename.split(/([_-])/).map((part, index) => (
                    <Fragment key={index}>{part}{(part === "_" || part === "-") && <wbr />}</Fragment>
                  ))}</strong>
                  <small>{Math.ceil((file.file_size || 0) / 1024)} KB</small>
                </div>
              </li>;
            })}
          </ul> : <p>No selected documents attached.</p>}
      </section>
    </div>
  </section>;
}
