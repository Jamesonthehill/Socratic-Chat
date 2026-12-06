import { useId, useState } from "react";
import Markdown from "react-markdown";
import LearningDifficultyChart from "./LearningDifficultyChart";

export function emphasizeFeedbackReason(text = "") {
  if (/\*\*[^*\n]+\*\*/.test(text)) return text;
  const reason = text.match(/\b(?:because|therefore|as a result|so that)\b[^.!?\n]*(?:[.!?]|$)/i)?.[0]
    || text.split(/(?<=[.!?])\s+|\n+/).find(part => /\b(?:must|needs? to|requires?|means)\b/i.test(part));
  return reason ? text.replace(reason, `**${reason}**`) : text;
}

function LearningJourneyPanel({ children }) {
  const [expanded, setExpanded] = useState(true);
  const contentId = useId();
  return <section className={`socratic-learning-summary${expanded ? " is-expanded" : ""}`} aria-label="Learning summary">
    <header className="learning-summary-heading">
      <h2>Your learning journey</h2>
      <button type="button" className="secondary compact" aria-expanded={expanded} aria-controls={contentId}
        onClick={() => setExpanded(value => !value)}>{expanded ? "Hide summary" : "Show summary"}</button>
    </header>
    <div className="learning-summary-body" id={contentId} hidden={!expanded} tabIndex={0}>
      {children}
    </div>
  </section>;
}

function elapsedSubmissionTime(startedAt, completedAt) {
  const elapsed = Date.parse(completedAt) - Date.parse(startedAt);
  if (!Number.isFinite(elapsed) || elapsed < 0) return null;
  const minutes = Math.floor(elapsed / 60000);
  if (minutes === 0) return "< 1 min";
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor(minutes / 60) % 24;
  const remainingMinutes = minutes % 60;
  return [days && `${days} d`, hours && `${hours} hr`, remainingMinutes && `${remainingMinutes} min`]
    .filter(Boolean).join(" ");
}

function SubmissionRecap({ submission, messages }) {
  if (!submission) return null;
  const elapsed = elapsedSubmissionTime(submission.startedAt, submission.completedAt);
  const studentMessages = messages.filter(message => message.role === "user");
  // The final reflection is saved in the transcript alongside chat messages.
  const includesReflection = Boolean(submission.reflection?.trim())
    && studentMessages.at(-1)?.content?.trim() === submission.reflection.trim();
  const turns = studentMessages.length - Number(includesReflection);

  return <section className="learning-submission-recap" aria-label="Submission recap">
    <header className="learning-recap-heading">
      <span className="learning-recap-mark" aria-hidden="true">✓</span>
      <h3>Your submission recap</h3>
    </header>
    <dl>
      {elapsed && <div className="learning-recap-time"><dt>Start to submission</dt><dd>{elapsed}</dd></div>}
      <div className="learning-recap-turns"><dt>Chat turns</dt><dd>{turns}</dd></div>
    </dl>
    <small>{elapsed && "Elapsed time includes breaks. "}Each message you sent to the tutor counts as a turn.</small>
  </section>;
}

export default function SocraticLearningSummary({ summary, completed, submission, messages = [], steps = [], metrics = {}, assignmentId, onUpdateFeedback, busy, onViewOriginal, canViewOriginal }) {
  if (!summary) {
    const showChart = completed && assignmentId && steps.length > 0;
    return submission || showChart ? (
      <LearningJourneyPanel>
        <SubmissionRecap submission={submission} messages={messages} />
        {showChart && <LearningDifficultyChart assignmentId={assignmentId} metrics={metrics} />}
      </LearningJourneyPanel>
    ) : null;
  }
  const savedReviews = summary.step_reviews || [];
  const reviews = steps.length ? steps.map((step, index) => ({
    step_index: index, title: step.title, goal: step.goal, source: step.source,
    ...savedReviews.find(review => review.step_index === index),
  })) : savedReviews;

  function reading(source) {
    const text = source?.text?.trim();
    if (!text) return null;
    const preferred = source.evidence_quote?.trim();
    const passage = preferred && text.includes(preferred) ? preferred : text;
    const excerpt = passage.length > 600 ? `${passage.slice(0, 600).replace(/\s+\S*$/, "")}…` : passage;
    return <aside className="learning-helpful-reading" aria-label="Helpful course reading">
      <span className="learning-reading-label">A USEFUL PART TO READ</span>
      <blockquote>{excerpt}</blockquote>
      <div className="learning-reading-footer"><small>{source.title || "Course material"}{source.page_number ? ` · Page ${source.page_number}` : ""}</small>
        {onViewOriginal && canViewOriginal?.(source) && <button type="button" className="secondary compact" onClick={() => onViewOriginal(source)}>Read in course material</button>}
      </div>
    </aside>;
  }

  return <LearningJourneyPanel>
    <SubmissionRecap submission={submission} messages={messages} />
    {assignmentId && <LearningDifficultyChart assignmentId={assignmentId} metrics={metrics} />}
    <h3>Your own summary</h3>
    <p className="student-reflection-text">{summary.student_reflection}</p>
    {reviews.length > 0 && <div className="learning-review-section-heading"><div><span>LOOK HOW FAR YOU’VE COME</span><h3>Step-by-step feedback</h3></div><b>{reviews.length} steps</b></div>}
    {!savedReviews.length && onUpdateFeedback && <div className="learning-feedback-update"><p>Your saved summary was created before step-by-step feedback was available.</p><button type="button" disabled={busy} onClick={onUpdateFeedback}>Generate step feedback</button></div>}
    {reviews.map(review => <section className="learning-step-review" key={review.step_index}>
      <header className="learning-review-header">
        <span className="learning-review-number" aria-hidden="true">{String(review.step_index + 1).padStart(2, "0")}</span>
        <div><span className="learning-review-kicker">A MOMENT FROM YOUR JOURNEY</span><h3 aria-label={`Step ${review.step_index + 1} · ${review.title}`}>{review.title}</h3></div>
      </header>
      <div className="learning-review-body">
      {review.goal && <details className="learning-review-goal"><summary>Learning goal</summary><p>{review.goal}</p></details>}
      <div className="learning-review-findings">
      {[["understood", "What you understood", "✓"], ["clarified", "What became clearer", "✦"], ["revisit", "A helpful reminder", "↻"]].map(([key, label, icon]) =>
        review[key]?.length > 0 && <div className={`learning-review-category is-${key}`} key={key}><h4><span aria-hidden="true">{icon}</span>{label}</h4>
          {review[key].map((finding, index) => <div className="learning-finding" key={index}>
            <Markdown>{emphasizeFeedbackReason(finding.explanation)}</Markdown>
          </div>)}
        </div>)}
      </div>
      {!["understood", "clarified", "revisit"].some(key => review[key]?.length) && <p>{savedReviews.some(item => item.step_index === review.step_index) ? "There is not enough conversation evidence to assess this step yet." : "Feedback has not been generated for this step yet."}</p>}
      {reading(review.source)}
      </div>
    </section>)}
    {summary.concepts_to_revisit?.length > 0 ? <section className="learning-revisit" aria-label="Concepts to revisit">
      <h3>Helpful reminders</h3>
      {summary.concepts_to_revisit.map((item, index) => <div key={index}>
        <Markdown>{item.correction}</Markdown>
        {reading(steps.find(step => step.source?.title === item.source_title)?.source)}
        {item.source_title && <small>Course source: {item.source_title}</small>}
      </div>)}
    </section> : summary.misconception_correction && <><h3>A helpful reminder</h3><Markdown>{summary.misconception_correction}</Markdown></>}
    {Object.keys(metrics).length > 0 && <details className="learning-chat-evidence">
      <summary>View activity details</summary>
      <ul>{Object.entries(metrics).map(([index, metric]) =>
        <li key={index}>Step {Number(index) + 1} · {Math.round(metric.elapsed_seconds / 60)} min elapsed · {metric.student_questions} student questions{metric.difficulty ? ` · Difficulty: ${metric.difficulty}` : ""}</li>)}</ul>
    </details>}
    <section className="learning-overall-feedback" aria-label="Overall tutor feedback">
      <span className="learning-overall-label">YOUR JOURNEY, TOGETHER</span>
      <h3>Overall tutor feedback</h3>
      <div className="learning-tutor-feedback"><Markdown>{emphasizeFeedbackReason(summary.final_comment)}</Markdown></div>
    </section>
  </LearningJourneyPanel>;
}
