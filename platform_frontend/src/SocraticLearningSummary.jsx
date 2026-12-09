import { useEffect, useId, useMemo, useState } from "react";
import Markdown from "react-markdown";
import LearningDifficultyChart from "./LearningDifficultyChart";
import SocraticSubmissionChart from "./SocraticSubmissionChart";

export function emphasizeFeedbackReason(text = "") {
  if (/\*\*[^*\n]+\*\*/.test(text)) return text;
  const reason = text.match(/\b(?:because|therefore|as a result|so that)\b[^.!?\n]*(?:[.!?]|$)/i)?.[0]
    || text.split(/(?<=[.!?])\s+|\n+/).find(part => /\b(?:must|needs? to|requires?|means)\b/i.test(part));
  return reason ? text.replace(reason, `**${reason}**`) : text;
}

function LearningJourneyPanel({ children, download }) {
  const [expanded, setExpanded] = useState(true);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState("");
  const contentId = useId();

  async function savePdf() {
    setDownloading(true);
    setDownloadError("");
    try {
      await download();
    } catch {
      setDownloadError("Could not download the learning summary. Please try again.");
    } finally {
      setDownloading(false);
    }
  }

  return <section className={`socratic-learning-summary${expanded ? " is-expanded" : ""}`} aria-label="Learning summary">
    <header className="learning-summary-heading">
      <h2>Your learning journey</h2>
      <div className="learning-summary-actions">
        {download && <button type="button" className="compact" disabled={downloading} onClick={savePdf}>
          {downloading ? "Preparing PDF…" : "Download PDF"}
        </button>}
        <button type="button" className="secondary compact" aria-expanded={expanded} aria-controls={contentId}
          onClick={() => setExpanded(value => !value)}>{expanded ? "Hide summary" : "Show summary"}</button>
      </div>
      {downloadError && <p className="learning-summary-download-error" role="alert">{downloadError}</p>}
    </header>
    <div className="learning-summary-body" id={contentId} hidden={!expanded} tabIndex={0}>
      {children}
    </div>
  </section>;
}

function elapsedSubmissionTime(elapsedSeconds) {
  if (elapsedSeconds === null) return null;
  const minutes = Math.floor(elapsedSeconds / 60);
  if (minutes === 0) return "< 1 min";
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor(minutes / 60) % 24;
  const remainingMinutes = minutes % 60;
  return [days && `${days} d`, hours && `${hours} hr`, remainingMinutes && `${remainingMinutes} min`]
    .filter(Boolean).join(" ");
}

function submissionElapsedSeconds(submission, now) {
  const endedAt = submission?.reviewing ? now : Date.parse(submission?.completedAt);
  const duration = endedAt - Date.parse(submission?.startedAt);
  return Number.isFinite(duration) && duration >= 0 ? Math.floor(duration / 1000) : null;
}

function chatTurnsByStep(messages, reflection, steps, stepBoundaries) {
  const lastStudentIndex = messages.findLastIndex(message => message.role === "user");
  const savedReflection = reflection?.trim();
  const reflectionIndex = savedReflection && messages[lastStudentIndex]?.content?.trim() === savedReflection
    ? lastStudentIndex : -1;

  const points = steps.map((step, index) => ({
    label: `Step ${index + 1}`,
    title: step.title,
    value: 0,
  }));
  let activeStep = 0;
  let total = 0;
  messages.forEach((message, index) => {
    if (stepBoundaries[index]?.index === activeStep + 2) activeStep += 1;
    if (message.role === "user" && index !== reflectionIndex) {
      total += 1;
      if (points[activeStep]) points[activeStep].value += 1;
    }
  });

  return {
    total,
    points: activeStep === points.length - 1 ? points : [{ label: "Whole assignment", value: total }],
  };
}

function feedbackSentences(text) {
  return text.split(/(?<=[.!?])\s+|\n+/)
    .map((sentence) => sentence.trim().replace(/^(?:[-*+]|\d+[.)])\s+/, ""))
    .filter(Boolean);
}

function emphasizeSummaryTakeaway(text, preferred) {
  const bold = /\*\*[^*\n]+\*\*|__[^_\n]+__/;
  const takeaway = preferred || (!bold.test(text) && feedbackSentences(text)[0]);
  if (!takeaway || bold.test(takeaway)) return text;
  return text.replace(takeaway, `**${takeaway}**`);
}

function feedbackCorrection(comment) {
  const sentences = feedbackSentences(comment);
  return sentences.find((sentence) =>
    /^(?:however|one area to improve|to improve)\b/i.test(sentence.replace(/^(?:\*\*|__)/, "")),
  ) ?? sentences.find((sentence) =>
    /\b(?:your|the)\s+(?:answer|reflection|explanation|reasoning)\b[^.!?]*\b(?:doesn['’]t|does not|needs? to|should|could improve)\b/i.test(sentence),
  );
}

function TutorFeedback({ summary }) {
  const comment = summary?.final_comment?.trim() || "";
  const nextAction = summary?.next_action?.trim() || "";
  if (!comment && !nextAction) return null;

  const correction = feedbackCorrection(comment);
  const correctionText = correction?.replace(/\*\*|__/g, "");
  const actionPhrase = /\*\*[^*\n]+\*\*|__[^_\n]+__/.test(nextAction)
    ? undefined : nextAction.match(/\b(?:try|practice|start by)\s+[^.!?\n]+[.!?]?/i)?.[0];

  return <section className="learning-overall-feedback" aria-label="Overall tutor feedback">
    <h3>Overall tutor feedback</h3>
    {comment && <div className="learning-tutor-feedback">
      <Markdown components={{
        strong: ({ children }) => <strong className={typeof children === "string" && correctionText?.includes(children)
          ? "socratic-adjustment-highlight" : undefined}>{children}</strong>,
      }}>{emphasizeSummaryTakeaway(comment, correction)}</Markdown>
    </div>}
    {nextAction && <div className="learning-next-action">
      <h4>What to practice next</h4>
      <Markdown>{emphasizeSummaryTakeaway(nextAction, actionPhrase)}</Markdown>
    </div>}
  </section>;
}

function SubmissionRecap({ submission, summary, messages, steps, stepBoundaries, metrics }) {
  const [now, setNow] = useState(Date.now);
  const reviewing = submission?.reviewing;
  useEffect(() => {
    if (!reviewing) return undefined;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [reviewing]);

  const reflection = submission?.reflection;
  const { total: turns, points } = useMemo(
    () => chatTurnsByStep(messages, reflection, steps, stepBoundaries),
    [messages, reflection, steps, stepBoundaries],
  );

  const stepTimes = useMemo(() => steps.flatMap((step, index) => {
    const seconds = metrics[String(index)]?.elapsed_seconds;
    return Number.isFinite(seconds) && seconds >= 0
      ? [{ label: `Step ${index + 1}`, title: step.title, value: seconds }]
      : [];
  }), [steps, metrics]);
  const elapsedSeconds = submissionElapsedSeconds(submission, now);
  const elapsed = elapsedSubmissionTime(elapsedSeconds);
  const timePoints = useMemo(() => {
    if (stepTimes.length) return stepTimes;
    return elapsedSeconds === null ? [] : [{ label: "Whole assignment", value: elapsedSeconds }];
  }, [stepTimes, elapsedSeconds]);

  if (!submission) return null;
  const timeTitle = stepTimes.length ? "Elapsed time by step" : "Assignment elapsed time";
  const turnsTitle = points[0].label === "Whole assignment" ? "Assignment chat turns" : "Chat turns by step";

  return <section className="learning-submission-recap" aria-label="Submission recap">
    <header className="learning-recap-heading">
      {!reviewing && <span className="learning-recap-mark" aria-hidden="true">✓</span>}
      <h3>Your submission recap</h3>
    </header>
    <dl>
      {elapsed && <div className="learning-recap-time">
        <dt>{reviewing ? "Elapsed time" : "Start to submission"}</dt><dd>{elapsed}</dd>
      </div>}
      <div className="learning-recap-turns"><dt>Chat turns</dt><dd>{turns}</dd></div>
    </dl>
    <TutorFeedback summary={summary} />
    <div className="learning-recap-charts">
      {timePoints.length > 0 && <SocraticSubmissionChart isDuration title={timeTitle} points={timePoints} />}
      <SocraticSubmissionChart title={turnsTitle} points={points} />
    </div>
  </section>;
}

export default function SocraticLearningSummary({
  summary, completed, submission, messages = [], steps = [], stepBoundaries = [], metrics = {},
  assignmentId, assignmentTitle, studentName, onUpdateFeedback, busy, onViewOriginal, canViewOriginal,
}) {
  const savedReviews = summary?.step_reviews || [];
  const reviews = steps.length ? steps.map((step, index) => ({
    step_index: index, title: step.title, goal: step.goal, source: step.source,
    ...savedReviews.find(review => review.step_index === index),
  })) : savedReviews;

  async function download() {
    const { downloadLearningSummaryPdf } = await import("./socratic-summary-pdf");
    const { total, points } = chatTurnsByStep(messages, submission?.reflection, steps, stepBoundaries);
    downloadLearningSummaryPdf({
      assignmentTitle, studentName, submission, summary, reviews, metrics,
      correction: feedbackCorrection(summary?.final_comment || ""),
      elapsed: elapsedSubmissionTime(submissionElapsedSeconds(submission, Date.now())),
      turns: total,
      turnPoints: points,
    });
  }

  if (!summary) {
    const showChart = completed && assignmentId && steps.length > 0;
    return submission || showChart ? (
      <LearningJourneyPanel download={submission ? download : undefined}>
        <SubmissionRecap submission={submission} messages={messages} steps={steps} stepBoundaries={stepBoundaries} metrics={metrics} />
        {showChart && <LearningDifficultyChart assignmentId={assignmentId} metrics={metrics} />}
      </LearningJourneyPanel>
    ) : null;
  }

  function reading(source) {
    const text = source?.text?.trim();
    if (!text) return null;
    const preferred = source.evidence_quote?.trim();
    const hasExactQuote = Boolean(preferred && text.includes(preferred));
    const passage = hasExactQuote ? preferred : text;
    const excerpt = passage.length > 600 ? `${passage.slice(0, 600).replace(/\s+\S*$/, "")}…` : passage;
    return <aside className="learning-helpful-reading" aria-label="Helpful course reading">
      <span className="learning-reading-label">A USEFUL PART TO READ</span>
      <blockquote>{hasExactQuote ? <mark className="socratic-evidence-highlight">{excerpt}</mark> : excerpt}</blockquote>
      <div className="learning-reading-footer"><small>{source.title || "Course material"}{source.page_number ? ` · Page ${source.page_number}` : ""}</small>
        {onViewOriginal && canViewOriginal?.(source) && <button type="button" className="secondary compact" onClick={() => onViewOriginal(source)}>Read in course material</button>}
      </div>
    </aside>;
  }

  return <LearningJourneyPanel download={download}>
    <SubmissionRecap submission={submission} summary={summary} messages={messages} steps={steps} stepBoundaries={stepBoundaries} metrics={metrics} />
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
    {!submission && <TutorFeedback summary={summary} />}
  </LearningJourneyPanel>;
}
