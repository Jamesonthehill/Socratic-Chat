import { useEffect, useState } from "react";
import { api } from "./api";
import { STEP_DIFFICULTY_OPTIONS } from "./stepDifficulty";
import "./socratic-assignment-analysis.css";

const metricFormat = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });

function duration(seconds) {
  if (seconds == null) return "Unavailable";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor(seconds / 3600) % 24;
  const minutes = Math.floor(seconds / 60) % 60;
  return [
    days && `${days} d`,
    hours && `${hours} hr`,
    minutes && `${minutes} min`,
    seconds < 3600 && (seconds % 60 || !minutes) ? `${seconds % 60} sec` : null,
  ].filter(Boolean).join(" ");
}

function DifficultyRatingsChart({ steps }) {
  const maxRatings = steps.reduce((max, step) => Math.max(max, step.responses ?? 0), 0);
  if (!maxRatings) return <p className="socratic-analysis-empty">No difficulty ratings yet.</p>;

  return <div className="socratic-rating-chart">
    <div className="socratic-rating-legend" aria-hidden="true">
      {STEP_DIFFICULTY_OPTIONS.map(({ value, label }) => (
        <span key={value}><i className={`difficulty-${value}`} />{label}</span>
      ))}
    </div>
    <div className="socratic-rating-plot">
      {steps.map(step => {
        const ratings = STEP_DIFFICULTY_OPTIONS.map(({ value, label }) => ({
          value, label, count: step.counts?.[value] ?? 0,
        }));
        return <div className="socratic-rating-row" key={step.step_index}>
          <div className="socratic-rating-heading">
            <span className="socratic-rating-step">Step {step.step_index + 1}</span>
            <strong>{step.title}</strong>
            <span className="socratic-rating-total">{step.responses ?? 0} rated</span>
          </div>
          <div className="socratic-rating-track" role="img"
            aria-label={`${step.title}. ${ratings.map(({ label, count }) => `${label}: ${count}`).join(", ")}.`}>
            {ratings.filter(({ count }) => count > 0).map(({ value, label, count }) => (
              <div key={value} className={`difficulty-${value}`}
                style={{ width: `${count / maxRatings * 100}%` }} title={`${label}: ${count}`}>
                {count / maxRatings >= 0.1 && <span aria-hidden="true">{count}</span>}
              </div>
            ))}
          </div>
        </div>;
      })}
      <div className="socratic-rating-scale" aria-hidden="true">
        <span>0</span><span>{maxRatings} {maxRatings === 1 ? "student" : "students"}</span>
      </div>
    </div>
  </div>;
}

function SubmissionBar({ value, max, children }) {
  return <div className="socratic-submission-bar">
    <span>{children}</span>
    {value != null && <span className="socratic-submission-bar-track" aria-hidden="true">
      <span style={{ width: `${max ? value / max * 100 : 0}%` }} />
    </span>}
  </div>;
}

function AnalysisOverview({ analysis }) {
  const submissionCount = analysis.submissions.length;
  const attempts = analysis.submissions.reduce((total, submission) => total + submission.question_attempts, 0);
  const ratings = analysis.steps.reduce((total, step) => total + (step.responses ?? 0), 0);
  return <dl className="socratic-analysis-metrics">
    <div className="socratic-metric socratic-metric--time">
      <dt>Average elapsed time</dt>
      <dd>{duration(analysis.average_elapsed_seconds)}</dd>
      <dd className="socratic-metric-note">Start to submission, including time away. {analysis.timed_submissions} with recorded times.</dd>
    </div>
    <div className="socratic-metric">
      <dt>Average question attempts</dt>
      <dd>{submissionCount ? metricFormat.format(attempts / submissionCount) : "Unavailable"}</dd>
      <dd className="socratic-metric-note">Per completed submission.</dd>
    </div>
    <div className="socratic-metric socratic-metric--ratings">
      <dt>Step ratings</dt>
      <dd>{metricFormat.format(ratings)}</dd>
      <dd className="socratic-metric-note">Across all guided steps.</dd>
    </div>
  </dl>;
}

export default function SocraticAssignmentAnalysis({ assignmentId }) {
  const [analysis, setAnalysis] = useState(null);
  const [loadError, setLoadError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    api(`/platform/assignments/${assignmentId}/socratic-analysis`, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setAnalysis(data); })
      .catch(() => { if (!controller.signal.aborted) setLoadError(true); });
    return () => controller.abort();
  }, [assignmentId]);

  const maxAttempts = analysis?.submissions.reduce((max, submission) => Math.max(max, submission.question_attempts), 0);
  const maxElapsed = analysis?.submissions.reduce((max, submission) => Math.max(max, submission.elapsed_seconds ?? 0), 0);

  return <section className="socratic-assignment-analysis" aria-labelledby="socratic-analysis-title">
    <header className="socratic-analysis-hero">
      <h2 id="socratic-analysis-title">Socratic assignment analysis</h2>
      {analysis && <AnalysisOverview analysis={analysis} />}
    </header>
    {loadError ? <p className="socratic-analysis-empty" role="alert">Could not load the assignment analysis. Reopen the assignment to try again.</p>
      : !analysis ? <p className="socratic-analysis-empty" role="status">Loading assignment analysis…</p>
      : <div className="socratic-analysis-panels">

        <section className="socratic-analysis-card" aria-labelledby="socratic-analysis-difficulty">
          <header className="socratic-analysis-card-heading">
            <h3 id="socratic-analysis-difficulty">Difficulty ratings by step</h3>
            {analysis.steps.length > 0 && <p>Each student’s latest saved rating for each step.</p>}
          </header>
          {analysis.steps.length ? <>
            <DifficultyRatingsChart steps={analysis.steps} />
            {analysis.steps.some(step => step.responses > 0) && <details className="socratic-rating-details">
              <summary>View rating counts</summary>
              <div className="table-wrap" role="region" aria-labelledby="socratic-analysis-difficulty" tabIndex={0}>
                <table aria-labelledby="socratic-analysis-difficulty">
                  <thead><tr>
                    <th scope="col">Learning step</th>
                    {STEP_DIFFICULTY_OPTIONS.map(option => <th scope="col" key={option.value}>{option.label}</th>)}
                    <th scope="col">Students rated</th>
                  </tr></thead>
                  <tbody>
                    {analysis.steps.map(step => <tr key={step.step_index}>
                      <th scope="row">{step.title}</th>
                      {STEP_DIFFICULTY_OPTIONS.map(option => <td key={option.value}>{step.counts?.[option.value] ?? 0}</td>)}
                      <td>{step.responses ?? 0}</td>
                    </tr>)}
                  </tbody>
                </table>
              </div>
            </details>}
          </> : <p className="socratic-analysis-empty">This assignment has no guided steps to rate.</p>}
        </section>

        <section className="socratic-analysis-card socratic-analysis-card--submissions" aria-labelledby="socratic-analysis-submissions">
          <header className="socratic-analysis-card-heading">
            <h3 id="socratic-analysis-submissions">Completed submissions</h3>
            {analysis.submissions.length > 0 && <p>Attempts count student replies and questions during tutoring, excluding redirected messages and the final reflection.</p>}
          </header>
          {analysis.submissions.length ? <>
            <div className="table-wrap" role="region" aria-labelledby="socratic-analysis-submissions" tabIndex={0}>
              <table aria-labelledby="socratic-analysis-submissions">
                <thead><tr>
                  <th scope="col">Student</th>
                  <th scope="col">Question attempts</th>
                  <th scope="col">Elapsed time</th>
                </tr></thead>
                <tbody>
                  {analysis.submissions.map(submission => <tr key={submission.student_id}>
                    <th scope="row">{submission.student_name}</th>
                    <td><SubmissionBar value={submission.question_attempts} max={maxAttempts}>{submission.question_attempts}</SubmissionBar></td>
                    <td><SubmissionBar value={submission.elapsed_seconds} max={maxElapsed}>{duration(submission.elapsed_seconds)}</SubmissionBar></td>
                  </tr>)}
                </tbody>
              </table>
            </div>
          </> : <p className="socratic-analysis-empty">No completed submissions yet.</p>}
        </section>
      </div>}
  </section>;
}
