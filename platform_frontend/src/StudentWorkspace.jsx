import { STEP_DIFFICULTY_OPTIONS } from "./stepDifficulty";
import SocraticLearningSummary from "./SocraticLearningSummary";
import { Children, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useParams } from "react-router-dom";
import Markdown from "react-markdown";
import PdfMaterialPreview from "./PdfMaterialPreview";
import { api, date, session, streamApi, TOOLS } from "./api";
import { Badge, GenerationStatus, Notice } from "./ui";
import MissionObjectiveProgress from "./MissionObjectiveProgress";

const SOCRATIC_TOUR_STEPS = [
  { selector: '[data-socratic-tour="materials"]', title: "Read the course materials", detail: "View or download the instructor-selected documents before you begin. You can return to them during the chat." },
  { selector: '[data-socratic-tour="learning-path"]', title: "Review the learning path", detail: "Follow these topics in order. Discuss each step with the tutor before continuing." },
  { demo: "start", title: "Start with the first example", detail: "Start assignment opens the tutor’s first situation and question." },
  { demo: "chat", title: "Discuss the example", detail: "Share your reasoning or ask a question. The tutor responds in the conversation." },
  { demo: "continue", title: "Continue to the next step", detail: "When the step is ready, continue. Your new star celebrates the step you finished before the next one begins." },
  { demo: "finish", title: "Finish the last topic", detail: "When you are ready to end the conversation, open your summary." },
  { demo: "summary", title: "Summarize and review feedback", detail: "Explain what you learned, get final feedback, and read it before submitting." },
  { demo: "submit", title: "Submit the assignment", detail: "Submit only after you have reviewed your final feedback." },
];
function SocraticTourPreview({ kind, onAdvance }) {
  return (
    <div className="socratic-tour-preview" aria-label="Example of the student experience">
      {kind === "start" && <>
        <div className="socratic-tour-preview-heading">Socratic Chat · Ready to begin</div>
        <button type="button" className="socratic-tour-preview-action is-highlighted" onClick={onAdvance}>Start assignment</button>
        <div className="socratic-tour-preview-message">Tutor: Let’s begin with the first example from your course materials. What do you notice?</div>
      </>}
      {kind === "chat" && <>
        <div className="socratic-tour-preview-heading">Socratic Chat · First topic</div>
        <div className="socratic-tour-preview-message">Tutor: What do you notice in this example?</div>
        <div className="socratic-tour-preview-message is-student">You: I think the first condition matters because…</div>
        <div className="socratic-tour-preview-message">Tutor: Good observation. What might happen if that condition changes?</div>
        <div className="socratic-tour-preview-composer is-highlighted">Write your answer or ask a question… <button type="button" onClick={onAdvance}>Send message</button></div>
      </>}
      {kind === "continue" && <>
        <div className="socratic-tour-preview-heading">Your learning path · Step 1 complete</div>
        <div className="socratic-tour-preview-message">Continue when the step is ready. A star lights up against a dark screen and joins your learning path.</div>
        <button type="button" className="socratic-tour-preview-action is-highlighted" onClick={onAdvance}>Continue to next step</button>
        <div className="socratic-tour-preview-next">★ Step 1 <span>→</span> Step 2</div>
      </>}
      {kind === "finish" && <>
        <div className="socratic-tour-preview-heading">Your learning path · Final topic</div>
        <div className="socratic-tour-preview-message">After discussing the final example, you can close the conversation.</div>
        <button type="button" className="socratic-tour-preview-action is-highlighted" onClick={onAdvance}>Finish conversation and summarize</button>
      </>}
      {kind === "summary" && <>
        <div className="socratic-tour-preview-heading">Summarize your learning</div>
        <div className="socratic-tour-preview-composer is-highlighted">In my own words, I learned…</div>
        <button type="button" className="socratic-tour-preview-action" onClick={onAdvance}>Get final feedback</button>
        <div className="socratic-tour-preview-message">Tutor feedback: Here is what you explained well and one idea to revisit.</div>
      </>}
      {kind === "submit" && <>
        <div className="socratic-tour-preview-heading">Final feedback reviewed</div>
        <div className="socratic-tour-preview-message">Your summary and feedback are ready. You can now complete the activity.</div>
        <button type="button" className="socratic-tour-preview-action is-highlighted is-submit" onClick={onAdvance}>Submit assignment</button>
      </>}
    </div>
  );
}

function SocraticSpotlightTour({ step, steps, onStep, onClose }) {
  const [rect, setRect] = useState(null);
  const closeRef = useRef(null);
  const current = steps[step];
  useEffect(() => { closeRef.current?.focus(); }, []);
  useEffect(() => {
    if (!current.selector) {
      setRect(null);
      return;
    }
    const target = document.querySelector(current.selector);
    if (!target) {
      setRect(null);
      return;
    }
    target.scrollIntoView?.({ block: "center", behavior: "smooth" });
    const update = () => {
      const bounds = target.getBoundingClientRect();
      const pad = 8;
      setRect({
        left: Math.max(0, bounds.left - pad),
        top: Math.max(0, bounds.top - pad),
        right: Math.min(window.innerWidth, bounds.right + pad),
        bottom: Math.min(window.innerHeight, bounds.bottom + pad),
      });
    };
    update();
    window.addEventListener("resize", update);
    window.addEventListener("scroll", update, true);
    return () => {
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", update, true);
    };
  }, [current.selector, current.title]);
  useEffect(() => {
    const escape = (event) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [onClose]);
  const left = rect?.left ?? 0;
  const top = rect?.top ?? 0;
  const right = rect?.right ?? 0;
  const bottom = rect?.bottom ?? 0;
  const cardWidth = Math.min(380, window.innerWidth - 32);
  const cardTop = bottom + 196 < window.innerHeight ? bottom + 16 : Math.max(16, top - 190);
  const cardLeft = Math.min(Math.max(16, left), window.innerWidth - cardWidth - 16);
  const demo = Boolean(current.demo);
  const advance = () => step === steps.length - 1 ? onClose() : onStep(step + 1);
  return createPortal(
    <div className="socratic-spotlight-tour" role="dialog" aria-label="Tutorial" aria-modal="false">
      {demo ? <div className="socratic-spotlight-shade is-full" onClick={onClose} /> : <>
        <div className="socratic-spotlight-shade" style={{ top: 0, left: 0, right: 0, height: top }} onClick={onClose} />
        <div className="socratic-spotlight-shade" style={{ top: bottom, left: 0, right: 0, bottom: 0 }} onClick={onClose} />
        <div className="socratic-spotlight-shade" style={{ top, left: 0, width: left, height: Math.max(0, bottom - top) }} onClick={onClose} />
        <div className="socratic-spotlight-shade" style={{ top, left: right, right: 0, height: Math.max(0, bottom - top) }} onClick={onClose} />
        <div className="socratic-spotlight-outline" style={{ left, top, width: Math.max(0, right - left), height: Math.max(0, bottom - top) }} aria-hidden="true" />
      </>}
      <div className={`socratic-spotlight-card${demo ? " is-demo" : ""}`} style={demo ? undefined : { top: cardTop, left: cardLeft, width: cardWidth }}>
        <div className="socratic-spotlight-card-top"><span>Tutorial · {step + 1} of {steps.length}</span><button ref={closeRef} type="button" className="quiet" aria-label="Close tutorial" onClick={onClose}>✕</button></div>
        <h3>{current.title}</h3>
        <p>{current.detail}</p>
        <p className="socratic-tour-demo-label">Preview only — the tutorial does not change your assignment.</p>
        {demo && <SocraticTourPreview kind={current.demo} onAdvance={advance} />}
        <div className="socratic-spotlight-actions">
          <button type="button" className="secondary compact" disabled={step === 0} onClick={() => onStep(step - 1)}>Back</button>
          <button type="button" className="compact" onClick={advance}>{step === steps.length - 1 ? "Done" : "Next"}</button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

function nextQuestion(messages) {
  const answer = [...(messages || [])]
    .reverse()
    .find((item) => item.role === "assistant" && !item.tutoring_guardrail)?.content;
  if (!answer) return "";
  const labeled = answer.match(/\*{0,2}Your next thinking step\*{0,2}\s*\n+([^\n]*\?)/i);
  if (labeled) return labeled[1].trim();
  if (!answer.trim().replace(/[\s*_`'\"]+$/, "").endsWith("?")) return "";
  const sentences = answer.split(/(?<=[.!?])\s+/).filter(Boolean);
  return [...sentences].reverse().find((sentence) => sentence.trim().replace(/[\s*_`'\"]+$/, "").endsWith("?"))?.trim() || "";
}

function emphasizeUnmarkedTutorText(text, purpose) {
  if (!text || /\*\*[^*\n]+\*\*/.test(text)) return text;
  const reason = text.match(/\b(?:because|therefore|as a result|so that)\b[^.!?\n]*(?:[.!?]|$)/i)?.[0]
    || text.split(/(?<=[.!?])\s+|\n+/).find((part) => /\b(?:must|needs? to|requires?|specifies?|means)\b/i.test(part));
  const questionCore = text.match(/\b(?:what|why|how|which|when|where|should|would|could|does|do|is|are)\b[^?\n]*\?/i)?.[0];
  const emphasis = purpose === "question" ? questionCore : reason;
  return emphasis ? text.replace(emphasis, `**${emphasis}**`) : text;
}

function currentStepQuestionCount(messages, stepStartedAtMessageCount) {
  const start = Math.max(0, Number(stepStartedAtMessageCount || 1) - 1);
  return new Set((messages || []).slice(start)
    .filter((item) => item.role === "assistant" && !item.tutoring_guardrail)
    .map((item) => (item.next_thinking_step || item.content?.match(/[^\n.!?]*\?/g)?.at(-1) || "").trim().toLocaleLowerCase())
    .filter(Boolean)).size;
}

function learningStepBoundary(message, steps) {
  if (message?.role !== "assistant" || message.tutoring_guardrail || !steps?.length) return null;
  const opening = String(message.content || "").match(/^Step (\d+): ([^\r\n]+)\r?\n+/);
  if (!opening) return null;
  const index = Number(opening[1]);
  if (index < 2 || index > steps.length || opening[2].trim() !== steps[index - 1].title?.trim()) return null;
  return { index, title: steps[index - 1].title, body: message.content.slice(opening[0].length).trim() };
}

function moneyBreakdownFromQuestion(text) {
  if (!text || !/\b(?:insert|pay|paid|coin|cash|change|costs?)\b/i.test(text)) return null;
  const priceMatch = text.match(/\b(?:costs?|price(?: is| of)?)\s*(?:\$|USD\s*)(\d+(?:\.\d{1,2})?)\b/i);
  if (!priceMatch) return null;
  const numberWords = { one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10 };
  const denominations = [
    { pattern: "large dollars?", label: "Large dollar", value: "$1.00" },
    { pattern: "half dollars?", label: "Half dollar", value: "$0.50" },
    { pattern: "quarters?", label: "Quarter", value: "$0.25" },
    { pattern: "dimes?", label: "Dime", value: "$0.10" },
    { pattern: "nickels?", label: "Nickel", value: "$0.05" },
    { pattern: "penn(?:y|ies)", label: "Penny", value: "$0.01" },
    { pattern: "dollars?", label: "Dollar", value: "$1.00" },
  ];
  const rows = [];
  for (const denomination of denominations) {
    const countMatch = text.match(new RegExp(`\\b(\\d+|one|two|three|four|five|six|seven|eight|nine|ten)\\s+${denomination.pattern}\\b`, "i"));
    if (countMatch) {
      rows.push({
        label: denomination.label,
        count: numberWords[countMatch[1].toLowerCase()] || Number(countMatch[1]),
        value: denomination.value,
      });
    }
  }
  return rows.length ? { rows, price: `$${Number(priceMatch[1]).toFixed(2)}` } : null;
}

function structuredEvidence(text) {
  const normalized = String(text || "").replace(/\s+/g, " ").trim();
  if (!normalized) return [];
  const fragments = normalized.split(/(?<=[.!?])\s+(?=[A-Z]|how\b|what\b|if\b|when\b)/i);
  return fragments.filter((fragment) => fragment.length >= 12).map((fragment) => {
    const excerpt = fragment.trim();
    let kind = "Source detail";
    if (/\b(?:sorry|refund(?:ed)?|ready|change|display|output|result)\b/i.test(excerpt)) {
      kind = "Outcome";
    } else if (/\b(?:insert|enter|choose|select|input|prompt)\b|\?/i.test(excerpt)) {
      kind = "Input or choice";
    } else if (/\b(?:check|must|require|enough|available|if|when)\b/i.test(excerpt)) {
      kind = "Rule or check";
    }
    return { kind, excerpt };
  });
}

function transcriptEvidence(text) {
  const source = String(text || "").replace(/\s+/g, " ").trim();
  const prompt = /What would you like\?\s*\([^)]*\)\s*:\s*([^\s]+)/gi;
  const matches = [...source.matchAll(prompt)];
  if (matches.length < 2) return null;
  const rows = matches.map((match, index) => {
    const segment = source.slice(match.index + match[0].length, matches[index + 1]?.index ?? source.length);
    const coins = [...segment.matchAll(/how many\s+([^?:]{2,35})\?\s*:\s*(\d+)/gi)]
      .map((entry) => `${entry[1].trim()}: ${entry[2]}`);
    const outcome = segment
      .replace(/Please insert coins\.?/gi, "")
      .replace(/how many\s+[^?:]{2,35}\?\s*:\s*\d+/gi, "")
      .trim();
    return { choice: match[1], coins, outcome: outcome || "—" };
  });
  return { initial: source.slice(0, matches[0].index).trim(), rows };
}

function sourceVisual(source, question = "") {
  if (!source?.text) return null;
  const original = String(source.text);
  const text = original.replace(/\s+/g, " ");
  const quote = String(source.evidence_quote || "").replace(/\s+/g, " ").trim();
  const menu = text.match(/(What would you like\?)\s*\(([^)]{3,100})\)/i);
  if (menu && (quote.toLowerCase().includes(menu[1].toLowerCase()) ||
    /(?:menu|choice|choose|size|order|option|prompt)/i.test(`${quote} ${question}`))) {
    const choices = menu[2].split(/[\/|,]/).map((choice) => choice.trim()).filter(Boolean);
    if (choices.length >= 2 && choices.length <= 10) {
      return { heading: "Choices shown in the source", columns: ["Source type", "Document text"],
        rows: choices.map((choice) => ["Menu choice", choice]),
        caption: `${menu[1]} (${menu[2].trim()})` };
    }
  }
  const transcript = transcriptEvidence(original);
  if (transcript) return {
    heading: "Choices and outcomes in the source",
    columns: ["Turn", "Choice", "Coins entered", "Recorded outcome"],
    rows: transcript.rows.slice(0, 8).map((row, index) => [String(index + 1), row.choice, row.coins.join(" · ") || "—", row.outcome]),
    note: transcript.rows.length > 8 ? `Showing 8 of ${transcript.rows.length} turns. Open the passage for the rest.` : "",
  };
  const lines = original.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  const tableLines = lines.filter((line) => line.includes("|"));
  if (tableLines.length >= 2) {
    const cells = tableLines.map((line) => line.replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim()));
    const width = cells[0].length;
    const rows = cells.slice(1).filter((row) => row.length === width && !row.every((cell) => /^:?-{2,}:?$/.test(cell)));
    if (width >= 2 && width <= 6 && rows.length) return {
      heading: "Table from the course material", columns: cells[0], rows: rows.slice(0, 10),
      note: rows.length > 10 ? `Showing 10 of ${rows.length} rows. Open the passage for the rest.` : "",
    };
  }
  const details = structuredEvidence(quote || text).slice(0, 4);
  return details.length ? { heading: "Source details at a glance", columns: ["Source type", "Document text"],
    rows: details.map((detail) => [detail.kind, detail.excerpt]) } : null;
}

function QuestionVisual({ source, question, onViewOriginal, canViewOriginal }) {
  if (!source?.text || !/\b(?:sample output|table|chart|diagram|figure|menu|choices?|options?|prompt)\b/i.test(question)) return null;
  const visual = sourceVisual(source, question);
  if (!visual) return null;
  return <section className="message-question-visual" role="region" aria-label="Question visual aid">
    <div className="message-question-visual-heading">
      <div><strong>Details for this question</strong><span>{visual.heading} · {source.title}{sourcePageNumber(source) ? ` · page ${sourcePageNumber(source)}` : ""}</span></div>
      {canViewOriginal?.(source) && <button type="button" className="quiet compact" onClick={() => onViewOriginal(source)}>View original page</button>}
    </div>
    {visual.caption && <p>{visual.caption}</p>}
    <div className="message-step-source-table"><table><thead><tr>{visual.columns.map((column) => <th key={column} scope="col">{column}</th>)}</tr></thead>
      <tbody>{visual.rows.map((row, index) => <tr key={index}>{row.map((cell, cellIndex) =>
        cellIndex === 0 ? <th key={cellIndex} scope="row">{cell}</th> : <td key={cellIndex}>{cell}</td>)}</tr>)}</tbody>
    </table></div>
    {visual.note && <small>{visual.note}</small>}
    <small>From the instructor-selected material. Use these details while you reason through the question.</small>
  </section>;
}

function sourcePageNumber(source) {
  const page = Number(source?.page_number || String(source?.title || "").match(/\bp\.\s*(\d+)$/i)?.[1]);
  return Number.isInteger(page) && page > 0 ? page : null;
}

const DOCUMENT_REFERENCE = /\b(?:sample output|page\s+\d+|section\s+\d+(?:\.\d+)*|table\s+\d+|figure\s+\d+|diagram\s+\d+)\b/gi;

function ReferenceText({ text, onOpen, enabled, keywords = [], highlightQuoted = false }) {
  if (!enabled) return <EmphasizedText text={text} keywords={keywords} highlightQuoted={highlightQuoted} />;
  const parts = [];
  let previous = 0;
  for (const match of String(text).matchAll(DOCUMENT_REFERENCE)) {
    if (match.index > previous) parts.push(<EmphasizedText key={`text-${previous}`} text={text.slice(previous, match.index)} keywords={keywords} highlightQuoted={highlightQuoted} />);
    parts.push(<button key={`reference-${match.index}`} type="button" className="source-reference-link"
      onClick={() => onOpen(match[0])} title={`Open ${match[0]} in course material`}>{match[0]}</button>);
    previous = match.index + match[0].length;
  }
  if (previous < text.length) parts.push(<EmphasizedText key={`text-${previous}`} text={text.slice(previous)} keywords={keywords} highlightQuoted={highlightQuoted} />);
  return parts.length ? parts : <EmphasizedText text={text} keywords={keywords} highlightQuoted={highlightQuoted} />;
}

function EmphasizedText({ text, keywords = [], highlightQuoted = false }) {
  const quotedTerms = highlightQuoted
    ? [...String(text).matchAll(/'([^'\n]{2,32})'|“([^”\n]{2,32})”|"([^"\n]{2,32})"/g)]
      .map((match) => match[1] || match[2] || match[3])
      .filter((term) => term.trim().split(/\s+/).length <= 4 && !/[.!?]/.test(term))
      .slice(0, 2)
    : [];
  const terms = [...keywords, ...quotedTerms]
    .map((keyword) => keyword.trim())
    .filter(Boolean)
    .sort((left, right) => right.length - left.length);
  if (!terms.length) return text;
  const escaped = terms.map((term) =>
    term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"),
  );
  const matcher = new RegExp(`(${escaped.join("|")})`, "gi");
  return text
    .split(matcher)
    .map((part, index) =>
      terms.some((term) => term.toLowerCase() === part.toLowerCase()) ? (
        <strong className="tutor-key-term" key={index}>{part}</strong>
      ) : (
        part
      ),
    );
}

function messageTime(createdAt) {
  const parsed = createdAt ? new Date(createdAt) : new Date();
  return new Intl.DateTimeFormat(undefined, {
    hour: "numeric",
    minute: "2-digit",
  }).format(Number.isNaN(parsed.getTime()) ? new Date() : parsed);
}

function maximumEvidenceWidth() {
  const workspaceWidth = window.innerWidth - 48;
  return Math.max(320, workspaceWidth - 444);
}

function SocraticThinkingMessage({ elapsedSeconds, progressEvents, awaitingChoice = false, children }) {
  const latest = progressEvents.at(-1);
  const understanding = latest?.understanding?.trim();
  const activity = ["drafting", "reviewing"].includes(latest?.stage)
    ? "preparing a reply from the course materials"
    : "checking the course materials";
  const summary = awaitingChoice
    ? "I found more than one possible meaning. Choose what you meant so I can continue."
    : understanding
    ? `I’m reading your message as “${understanding}” and ${activity}.`
    : latest?.stage === "understanding"
      ? "I’m working out what you mean before checking the course materials."
      : latest?.stage
        ? "I’m checking your message against the course materials."
        : "I’m reading your message to understand what help you need.";
  return (
    <div className={`socratic-progress-card${awaitingChoice ? " is-awaiting-clarification" : ""}`} aria-live="polite">
      <GenerationStatus
        title="Socratic tutor"
        message={summary}
        elapsedSeconds={elapsedSeconds}
        ariaLabel={awaitingChoice ? "Socratic tutor is waiting for your choice" : "Socratic tutor is preparing your reply"}
        messageCard
        atomLogo
        showElapsed={!awaitingChoice}
      />
      {children}
      <div className="socratic-progress-runway" aria-hidden="true"><span /></div>
    </div>
  );
}

function StarMedal() {
  return (
    <svg className="student-star-medal" viewBox="0 0 64 64" aria-hidden="true" focusable="false">
      <path d="M15 39 5 58l13-4 9 9 5-20z" fill="#f46c5b" stroke="#30253a" strokeWidth="3" strokeLinejoin="round" />
      <path d="m49 39 10 19-13-4-9 9-5-20z" fill="#f46c5b" stroke="#30253a" strokeWidth="3" strokeLinejoin="round" />
      <path d="m32 3 8 16 18 3-13 12 3 18-16-9-16 9 3-18L6 22l18-3z" fill="#ffc43d" stroke="#30253a" strokeWidth="3.5" strokeLinejoin="round" />
      <path d="M32 7 25 21 10 23l16 5z" fill="#fff064" opacity=".9" />
      <circle cx="32" cy="31" r="16" fill="#ffe15a" stroke="#30253a" strokeWidth="3" />
      <path d="m32 20 3.5 7 7.5 1-5.5 5.5 1.4 7.5-6.9-4-6.9 4 1.4-7.5L21 28l7.5-1z" fill="#ffbf33" stroke="#30253a" strokeWidth="2.5" strokeLinejoin="round" />
      <path d="M16 43q16 11 32 0l-5 11q-11 8-22 0z" fill="#6bcbd0" stroke="#30253a" strokeWidth="3" strokeLinejoin="round" />
      <path d="M22 47q10 5 20 0" fill="none" stroke="#e8ffff" strokeWidth="2" strokeLinecap="round" />
    </svg>
  );
}

function StepPadlock() {
  return (
    <span className="student-step-padlock" aria-hidden="true">
      <svg viewBox="0 0 48 58" focusable="false">
        <g className="student-padlock">
          <g className="student-padlock-shackle">
            <path d="M14 28v-9a10 10 0 0 1 20 0v9" fill="none" stroke="#7189a4" strokeWidth="6" strokeLinecap="round" />
          </g>
          <g className="student-padlock-body">
            <rect x="6" y="27" width="36" height="27" rx="6" fill="#52627f" stroke="#354460" strokeWidth="3" />
            <circle cx="24" cy="38" r="3" fill="#d6e3f2" />
            <path d="m24 40-3 7h6z" fill="#d6e3f2" />
          </g>
        </g>
      </svg>
    </span>
  );
}

// Let the 700ms mission gauge fill finish, then leave a moment to read it.
const GAUGE_BEFORE_STAR_MS = 1600;
const STAR_FLIGHT_MS = 2400;
const STAR_POP_MS = 1000;
const STEP_UNLOCK_MS = 820;
const STEP_UNLOCK_STYLE = { "--step-unlock-duration": `${STEP_UNLOCK_MS}ms` };
const SUBMIT_STAR_FINALE_MS = 2900;

function LearningPathProgress({ completed, total, stage, started }) {
  const starRefs = useRef([]);
  const previousStage = useRef(stage);
  const [displayedCompleted, setDisplayedCompleted] = useState(completed);
  const [flyingStar, setFlyingStar] = useState(null);
  const [advancing, setAdvancing] = useState(false);
  const [justEarnedIndex, setJustEarnedIndex] = useState(null);

  useEffect(() => {
    if (justEarnedIndex === null) return undefined;
    const timer = window.setTimeout(() => setJustEarnedIndex(null), STAR_POP_MS);
    return () => window.clearTimeout(timer);
  }, [justEarnedIndex]);

  useEffect(() => {
    if (previousStage.current !== stage) {
      previousStage.current = stage;
      setJustEarnedIndex(completed > displayedCompleted ? completed - 1 : null);
      setDisplayedCompleted(completed);
      setFlyingStar(null);
      setAdvancing(false);
      return;
    }
    if (completed < displayedCompleted) {
      setDisplayedCompleted(completed);
      setFlyingStar(null);
      setAdvancing(false);
      setJustEarnedIndex(null);
      return;
    }
    if (completed === displayedCompleted) return;
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches) {
      setDisplayedCompleted(completed);
      return;
    }
    let flightTimer;
    const gaugeTimer = window.setTimeout(() => {
      const destination = starRefs.current[displayedCompleted]?.getBoundingClientRect();
      if (!destination) {
        setDisplayedCompleted(completed);
        return;
      }
      const centerX = window.innerWidth / 2;
      const centerY = window.innerHeight / 2;
      setFlyingStar({
        dx: destination.left + destination.width / 2 - centerX,
        dy: destination.top + destination.height / 2 - centerY,
      });
      setAdvancing(true);
      flightTimer = window.setTimeout(() => {
        setJustEarnedIndex(displayedCompleted);
        setDisplayedCompleted((value) => value + 1);
        setFlyingStar(null);
        setAdvancing(false);
      }, STAR_FLIGHT_MS);
    }, GAUGE_BEFORE_STAR_MS);
    return () => {
      window.clearTimeout(gaugeTimer);
      window.clearTimeout(flightTimer);
    };
  }, [completed, displayedCompleted, stage]);

  return (
    <div className={`student-learning-progress${advancing ? " is-advancing" : ""}`}>
      <div className="student-learning-progress-heading">
        <p aria-live="polite">{completed} of {total} mission stars earned</p>
        <strong>{started ? `Mission ${stage} of ${total}` : `${total} mission${total === 1 ? "" : "s"}`}</strong>
      </div>
      <div className="student-learning-stars" role="progressbar" aria-label="Learning path progress" aria-valuemin={0} aria-valuemax={total} aria-valuenow={completed} aria-valuetext={`${completed} of ${total} stars earned`} style={{ "--star-columns": Math.min(total, 10) }}>
        {Array.from({ length: total }, (_, index) => (
          <span ref={(element) => { starRefs.current[index] = element; }} key={index}
            className={`student-learning-star${index < displayedCompleted ? " is-earned" : ""}${index === displayedCompleted && flyingStar ? " is-arriving" : ""}${index === justEarnedIndex ? " is-popping" : ""}`}
            style={{ "--star-shine-delay": `${index * 480}ms` }}
            aria-hidden="true"><StarMedal />{index === justEarnedIndex && (
              <span className="student-star-pop-sparks">{Array.from({ length: 8 }, (_, spark) => (
                <i key={spark} style={{ "--spark-angle": `${spark * 45}deg` }}>✦</i>
              ))}</span>
            )}</span>
        ))}
      </div>
      {flyingStar && createPortal(<div className="student-star-celebration" aria-label="Step complete" role="status">
        <span className="student-star-celebration-sparkles" aria-hidden="true">✦ ✧ ✦</span>
        <span className="student-learning-flying-star" aria-hidden="true" style={{
          "--star-dx": `${flyingStar.dx}px`, "--star-dy": `${flyingStar.dy}px`,
        }}><StarMedal /></span>
        <strong className="student-star-celebration-label">Stage complete!</strong>
      </div>, document.body)}
    </div>
  );
}

function ConceptCheck({
  check,
  selectedOption,
  busy,
  hintVisible,
  onShowHint,
  onSelect,
}) {
  return (
    <section className="concept-check">
      <div className="concept-check-heading">
        <p className="context">Quick concept check</p>
        <button
          type="button"
          className="secondary compact"
          aria-expanded={hintVisible}
          onClick={onShowHint}
        >
          {hintVisible ? "Hide hint" : "Show hint"}
        </button>
      </div>
      {hintVisible && (
        <p className="concept-check-hint" role="note">
          <strong>Hint:</strong> {check.hint}
        </p>
      )}
      <fieldset disabled={busy}>
        <legend>{check.question}</legend>
        <div className="concept-check-options">
          {check.options.map((option, index) => (
            <label
              className={`concept-check-option${
                selectedOption === index ? " is-selected" : ""
              }`}
              key={option.id}
            >
              <input
                type="radio"
                name="concept-check-option"
                value={index}
                checked={selectedOption === index}
                onChange={() => onSelect(index)}
              />
              <span>{option.text}</span>
            </label>
          ))}
        </div>
      </fieldset>
      {busy && <p className="help" role="status">Checking your answer…</p>}
    </section>
  );
}

function EvidenceDrawer({
  assignmentId,
  evidence,
  width,
  onClose,
  onResizeStart,
  onResize,
  onResizeEnd,
  onResizeKeyDown,
}) {
  const [diagram, setDiagram] = useState(null);
  const [diagramBusy, setDiagramBusy] = useState(false);
  const [diagramError, setDiagramError] = useState("");
  useEffect(() => {
    setDiagram(null);
    setDiagramBusy(false);
    setDiagramError("");
  }, [evidence?.chunk_id]);
  async function createDiagram() {
    if (!assignmentId || !evidence?.chunk_id) return;
    setDiagramBusy(true);
    setDiagramError("");
    try {
      const result = await api(`/platform/assignments/${assignmentId}/evidence-diagram`, {
        method: "POST", body: { chunk_id: evidence.chunk_id },
      });
      if (!result.steps?.length) {
        setDiagramError("This passage does not have a clear sequence to diagram. The organized source details remain below.");
      } else {
        setDiagram(result.steps);
      }
    } catch (error) {
      setDiagramError(error.message);
    } finally {
      setDiagramBusy(false);
    }
  }
  useEffect(() => {
    if (!evidence) return;
    const closeOnEscape = (event) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", closeOnEscape);
    return () => {
      window.removeEventListener("keydown", closeOnEscape);
      document.body.classList.remove("is-resizing-evidence");
    };
  }, [evidence, onClose]);

  if (!evidence) return null;
  const details = structuredEvidence(evidence.text);
  const transcript = transcriptEvidence(evidence.text);
  return (
    <aside
      className="evidence-drawer"
      id="evidence-document-drawer"
      role="dialog"
      aria-label={`Evidence document: ${evidence.title}`}
      style={{ "--evidence-drawer-width": `${width}px` }}
    >
      <div
        className="evidence-drawer-resizer"
        role="separator"
        aria-label="Resize evidence document"
        aria-orientation="vertical"
        aria-valuemin={320}
        aria-valuemax={maximumEvidenceWidth()}
        aria-valuenow={Math.round(width)}
        tabIndex={0}
        onPointerDown={onResizeStart}
        onPointerMove={onResize}
        onPointerUp={onResizeEnd}
        onPointerCancel={onResizeEnd}
        onKeyDown={onResizeKeyDown}
      />
      <header className="evidence-drawer-header">
        <div>
          <span>Evidence document</span>
          <h2>{evidence.title}</h2>
        </div>
        <button
          type="button"
          className="quiet evidence-drawer-close"
          aria-label="Close evidence document"
          onClick={onClose}
          autoFocus
        >
          ×
        </button>
      </header>
      <div className="evidence-drawer-meta">
        {evidence.page_number && <span>Page {evidence.page_number}</span>}
        {evidence.chunk_id && <span>Passage {evidence.chunk_id}</span>}
        <span>Published assignment snapshot</span>
      </div>
      {!diagram && <div className="evidence-diagram-actions">
        <button type="button" className="secondary compact" onClick={createDiagram} disabled={diagramBusy || !assignmentId}>
          {diagramBusy ? "Making visual steps…" : "Make visual steps"}
        </button>
      </div>}
      {diagramError && <p className="help" role="status">{diagramError}</p>}
      {!diagram && <section className="evidence-structured" aria-label="Structured source evidence">
        <h3>Evidence at a glance</h3>
        <p className="help">These are exact details from the selected passage, organized for reading—not a generated answer.</p>
        {transcript ? <>
          {transcript.initial && <p className="evidence-initial-stock"><strong>Before the first choice:</strong> {transcript.initial}</p>}
          <div className="evidence-transcript-table"><table>
            <thead><tr><th scope="col">Turn</th><th scope="col">Choice</th><th scope="col">Coins entered</th><th scope="col">Recorded outcome</th></tr></thead>
            <tbody>{transcript.rows.map((row, index) => <tr key={index}>
              <th scope="row">{index + 1}</th><td>{row.choice}</td><td>{row.coins.length ? row.coins.join(" · ") : "—"}</td><td>{row.outcome}</td>
            </tr>)}</tbody>
          </table></div>
        </> : details.length ? <ol>{details.slice(0, 12).map((detail, index) => <li key={`${index}-${detail.excerpt}`}>
          <span>{detail.kind}</span><p>{detail.excerpt}</p>
        </li>)}</ol> : <p className="help">No readable details were extracted from this passage.</p>}
        {!transcript && details.length > 12 && <p className="help">Showing 12 of {details.length} organized source details.</p>}
      </section>}
      {diagram && <section className="evidence-flow" aria-label="Visual steps from this passage">
        <h3>Passage flow</h3>
        <p className="help">Each step is quoted from this passage, in source order.</p>
        <ol>{diagram.map((step, index) => <li key={`${index}-${step}`}><span>Step {index + 1}</span><p>{step}</p></li>)}</ol>
      </section>}
      <p className="evidence-drawer-note">
        This passage comes from the frozen document version attached when the
        assignment was published.
      </p>
    </aside>
  );
}

function SocraticMessage({
  message,
  studentName,
  isPending = false,
  isNewReply = false,
  currentReply = false,
  latest,
  paused,
  thinkingStep,
  keywords,
  sources,
  stepSource,
  responseSeconds,
  onViewOriginal,
  canViewOriginal,
  onOpenReference,
  canOpenReference,
}) {
  const [showSources, setShowSources] = useState(false);
  const moneyBreakdown = message.role === "assistant" && !message.tutoring_guardrail
    ? moneyBreakdownFromQuestion(message.content) || (latest ? moneyBreakdownFromQuestion(thinkingStep) : null)
    : null;
  const question =
    message.role === "assistant" && !message.tutoring_guardrail
      ? message.next_thinking_step || (latest ? thinkingStep : nextQuestion([message]))
      : "";
  const showQuestion = !paused && question.trim().replace(/[\s*_`'\"]+$/, "").endsWith("?");
  const lead =
    showQuestion && message.content.trim().endsWith(question)
      ? message.content.trim().slice(0, -question.length).trim()
      : message.content;
  const preferredSource = sources?.[0] || stepSource;
  const visualQuestion = showQuestion ? question : message.content;
  const visualSource = message.role === "assistant" && !message.tutoring_guardrail ? [stepSource, ...(sources || [])]
    .filter(Boolean).find((source) => sourceVisual(source, visualQuestion)) : null;
  const openReference = (phrase) => onOpenReference?.(phrase, preferredSource);
  const renderReferences = (children, emphasize = true) => Children.map(children, (child) => typeof child === "string"
    ? <ReferenceText text={child} onOpen={openReference} enabled={message.role === "assistant" && canOpenReference}
        keywords={emphasize && message.role === "assistant" ? keywords : []}
        highlightQuoted={emphasize && message.role === "assistant"} />
    : child);
  const referenceMarkdown = {
    p: ({ children }) => <p>{renderReferences(children)}</p>,
    strong: ({ children }) => <strong className={message.role === "assistant" ? "tutor-key-term" : undefined}>{renderReferences(children, false)}</strong>,
    em: ({ children }) => <em>{renderReferences(children)}</em>,
    li: ({ children }) => <li>{renderReferences(children)}</li>,
  };
  const questionMarkdown = {
    ...referenceMarkdown,
    p: ({ children }) => <p>{renderReferences(children, false)}</p>,
    em: ({ children }) => <em>{renderReferences(children, false)}</em>,
    li: ({ children }) => <li>{renderReferences(children, false)}</li>,
  };
  return (
    <article
      className={`message socratic-message-card ${message.role}${isPending ? " is-pending" : ""}${currentReply ? " is-current-reply" : ""}${isNewReply ? " is-new-reply" : ""}`}
    >
      <header className="message-card-header">
        <div className="message-card-identity">
          <span className="message-avatar" aria-hidden="true">
            {message.role === "user"
              ? studentName.charAt(0).toUpperCase()
              : "S"}
          </span>
          <strong>
            {message.role === "user" ? studentName : "Socratic tutor"}
          </strong>
        </div>
        <div className="message-card-meta">
          {isPending && <span>Sending…</span>}
          <time>{messageTime(message.created_at)}</time>
          {latest && responseSeconds !== null && (
            <span>Generated in {Math.max(1, Math.round(responseSeconds))}s</span>
          )}
        </div>
      </header>
      <div className="message-card-body">
        {message.role === "assistant" && showQuestion ? (
          <>
            {lead && (
              <div className="prose message-lead">
                <Markdown components={questionMarkdown}>{emphasizeUnmarkedTutorText(lead, "reason")}</Markdown>
              </div>
            )}
            <section
              className="message-thinking-step"
              aria-label="Your next thinking step"
            >
              <span>Your next thinking step</span>
              <div className="message-thinking-question">
                <Markdown components={questionMarkdown}>{emphasizeUnmarkedTutorText(question, "question")}</Markdown>
              </div>
            </section>
          </>
        ) : (
          <div className="prose">
            <Markdown components={message.role === "assistant" ? questionMarkdown : referenceMarkdown}>{message.content}</Markdown>
          </div>
        )}
      </div>
      {visualSource && <QuestionVisual source={visualSource} question={visualQuestion}
        onViewOriginal={onViewOriginal} canViewOriginal={canViewOriginal} />}
      {moneyBreakdown && <section className="message-calculation-aid" aria-label="Money breakdown">
        <strong>Organize the amounts</strong>
        <p>Use the counts from the question to work out each amount, then compare the total with the sandwich price.</p>
        <table>
          <thead><tr><th scope="col">Coin</th><th scope="col">Count</th><th scope="col">Each</th><th scope="col">Amount</th></tr></thead>
          <tbody>{moneyBreakdown.rows.map((row) => <tr key={row.label}>
            <th scope="row">{row.label}</th><td>{row.count}</td><td>{row.value}</td><td>?</td>
          </tr>)}</tbody>
          <tfoot><tr><th scope="row" colSpan="3">Total inserted</th><td>?</td></tr>
            <tr><th scope="row" colSpan="3">Sandwich price</th><td>{moneyBreakdown.price}</td></tr>
            <tr><th scope="row" colSpan="3">Change</th><td>?</td></tr></tfoot>
        </table>
      </section>}
      {message.role === "assistant" && sources?.length > 0 && (
        <div className="message-evidence">
          <button type="button" className="quiet compact" aria-expanded={showSources} onClick={() => setShowSources((current) => !current)}>
            {showSources ? "Hide supporting sources" : "View supporting sources"}
          </button>
          {showSources && <div className="message-supporting-sources">
            {sources.filter((source) => canViewOriginal?.(source)).map((source, index) => (
              <button key={source.chunk_id || index} type="button" className="source-page-button"
                onClick={() => onViewOriginal(source)}>
                {source.title}{sourcePageNumber(source) ? ` · page ${sourcePageNumber(source)}` : ""}
              </button>
            ))}
          </div>}
        </div>
      )}
    </article>
  );
}

function Result({ result }) {
  if (!result) return null;
  const evaluation = result.evaluation;
  return (
    <section className="result">
      <h2 className="result-complete-title">Assignment complete</h2>
      <p>Your work has been saved and your professor can see your progress.</p>
      {evaluation && (
        <>
          <div className="result-stats">
            <span>
              Reflection depth{" "}
              <strong>{evaluation.reflection_depth_score}</strong>
            </span>
            <span>
              Confidence <strong>{evaluation.confidence_level}</strong>
            </span>
            <span>
              Engagement <strong>{evaluation.engagement_score}</strong>
            </span>
          </div>
          {[
            ["Topics covered", evaluation.topics_covered],
            ["Topics to revisit", evaluation.missing_topics],
            ["Misconceptions to review", evaluation.misconceptions],
          ].map(([title, items]) =>
            items?.length ? (
              <div key={title}>
                <h3>{title}</h3>
                <ul>
                  {items.map((x, i) => (
                    <li key={i}>{x}</li>
                  ))}
                </ul>
              </div>
            ) : null,
          )}
        </>
      )}
      {result.similar?.length > 0 && (
        <>
          <h3>Related experiences</h3>
          {result.similar.map((item, i) => (
            <article className="related" key={i}>
              <p>
                <strong>Challenge:</strong> {item.challenge}
              </p>
              <p>
                <strong>Solution:</strong> {item.solution}
              </p>
            </article>
          ))}
        </>
      )}
    </section>
  );
}

export function ImprovementConsentDialog({ busy, complete = false, error, onChoose, onClose }) {
  const dialog = useRef(null);
  useEffect(() => { dialog.current.showModal(); }, []);
  return <dialog ref={dialog} className="improvement-consent-dialog" aria-labelledby="improvement-consent-title"
    onClose={onClose} onCancel={event => { if (busy || complete) event.preventDefault(); }}>
    {complete ? <div className="submission-celebration" role="status">
      <div className="submission-success-mark" aria-hidden="true">✓{Array.from({ length: 8 }, (_, index) => <i key={index} style={{ "--spark-angle": `${index * 45}deg` }} />)}</div>
      <h2 id="improvement-consent-title">Assignment submitted!</h2>
      <p>Your work and sharing preference have been saved.</p>
    </div> : <>
    <button type="button" className="quiet improvement-consent-close" aria-label="Close sharing dialog"
      disabled={busy} onClick={() => dialog.current.close()}>×</button>
    <span className="improvement-consent-icon" aria-hidden="true">✦</span>
    <h2 id="improvement-consent-title">Help us improve the course materials?</h2>
    <p>May our team use this chat, learning summary, and step difficulty ratings to improve the course materials?</p>
    <div className="improvement-consent-actions">
      <button type="button" disabled={busy} onClick={() => onChoose("this_submission")}>Share this submission and submit</button>
      <button type="button" className="secondary" disabled={busy} onClick={() => onChoose("without_sharing")}>Submit without sharing</button>
    </div>
    {busy && <p className="submission-saving" role="status"><span aria-hidden="true" />Submitting your assignment…</p>}
    {error && <p role="alert">{error}</p>}
    </>}
  </dialog>;
}

function StepDifficultyDialog({ busy, error, stepTitle, onChoose, onClose }) {
  const dialog = useRef(null);
  const lastRatingIndex = STEP_DIFFICULTY_OPTIONS.length - 1;
  const [ratingIndex, setRatingIndex] = useState(lastRatingIndex / 2);
  const rating = STEP_DIFFICULTY_OPTIONS[ratingIndex];
  useEffect(() => { dialog.current.showModal(); }, []);
  return <dialog ref={dialog} className="step-difficulty-dialog" aria-labelledby="step-difficulty-title"
    onClose={onClose} onCancel={event => { if (busy) event.preventDefault(); }}>
    <header className="step-difficulty-heading">
      <h2 id="step-difficulty-title">How difficult was this step for you?</h2>
      {stepTitle && <p>{stepTitle}</p>}
    </header>
    <div className={`step-difficulty-gauge is-${rating.value}`} style={{ "--gauge-fill": `${100 * ratingIndex / lastRatingIndex}%` }}>
      <div className="step-difficulty-readout">
        <strong>{rating.label}</strong>
        <p>{rating.description}</p>
      </div>
      <input className="step-difficulty-slider" type="range" min={0} max={lastRatingIndex} step={1}
        value={ratingIndex} disabled={busy} aria-label="Step difficulty" aria-valuetext={rating.label}
        onChange={event => setRatingIndex(event.currentTarget.valueAsNumber)} />
      <div className="step-difficulty-scale" aria-hidden="true">
        {STEP_DIFFICULTY_OPTIONS.map(({ value, label }) => (
          <span key={value} className={value === rating.value ? "is-current" : undefined}>{label}</span>
        ))}
      </div>
    </div>
    <div className="step-difficulty-footer">
      <div className="step-difficulty-actions">
        <button className="secondary compact" type="button" disabled={busy} onClick={() => onChoose("skipped")}>Skip</button>
        <button type="button" disabled={busy} onClick={() => onChoose(rating.value)}>Save rating</button>
      </div>
      {busy && <p role="status">Saving your response…</p>}
      {error && <p role="alert">{error}</p>}
    </div>
  </dialog>;
}

export default function StudentWorkspace({ user, preview = null }) {
  const [difficultyOpen, setDifficultyOpen] = useState(false);
  const [consentOpen, setConsentOpen] = useState(false);
  const [consentComplete, setConsentComplete] = useState(false);
  useEffect(() => {
    if (!consentComplete) return;
    const timer = setTimeout(() => { setConsentOpen(false); setConsentComplete(false); }, 1800);
    return () => clearTimeout(timer);
  }, [consentComplete]);
  const studentName = user?.display_name?.trim() || user?.username || "Student";
  const { id } = useParams();
  const [assignment, setAssignment] = useState(null),
    [attempt, setAttempt] = useState(null),
    [message, setMessage] = useState(""),
    [intentConfirmation, setIntentConfirmation] = useState(""),
    [clarificationDraft, setClarificationDraft] = useState(""),
    [studentReflection, setStudentReflection] = useState("");
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [outgoingMessage, setOutgoingMessage] = useState(null),
    [loaded, setLoaded] = useState(false),
    [generationStartedAt, setGenerationStartedAt] = useState(null),
    [generationSeconds, setGenerationSeconds] = useState(0),
    [progressEvents, setProgressEvents] = useState([]),
    [lastGenerationSeconds, setLastGenerationSeconds] = useState(null),
    [newReplyIndex, setNewReplyIndex] = useState(null),
    [finalFeedbackBusy, setFinalFeedbackBusy] = useState(false),
    [selectedEvidence, setSelectedEvidence] = useState(null),
    [materials, setMaterials] = useState([]),
    [materialsLoading, setMaterialsLoading] = useState(false),
    [materialBusy, setMaterialBusy] = useState(null),
    [materialBusyAction, setMaterialBusyAction] = useState(null),
    [materialError, setMaterialError] = useState(""),
    [materialPreview, setMaterialPreview] = useState(null),
    [materialZoom, setMaterialZoom] = useState(100),
    [evidenceWidth, setEvidenceWidth] = useState(420),
    [chatExpanded, setChatExpanded] = useState(false),
    [socraticGuideOpen, setSocraticGuideOpen] = useState(false),
    [socraticTourStep, setSocraticTourStep] = useState(0);
  const [selectedConceptOption, setSelectedConceptOption] = useState(null),
    [conceptCheckHintVisible, setConceptCheckHintVisible] = useState(false),
    [unlockingStepIndex, setUnlockingStepIndex] = useState(null),
    [showLearningSummary, setShowLearningSummary] = useState(false),
    [submitStarFinale, setSubmitStarFinale] = useState(null);
  const endRef = useRef(null),
    messagesRef = useRef(null),
    learningPathRef = useRef(null),
    pending = useRef(null),
    reflectionPending = useRef(null),
    inputRef = useRef(null),
    summaryFormRef = useRef(null),
    summaryInputRef = useRef(null),
    submitButtonRef = useRef(null),
    previousSubmitReady = useRef(null),
    focusComposerAfterReply = useRef(false),
    evidenceResize = useRef(null);
  const restrictClipboard = loaded && !preview && assignment?.tool === "socratic";
  const currentLearningStep = attempt?.engine_state?.socratic?.learning_step_index ?? 0;
  const submitReady = loaded && assignment?.tool === "socratic" && attempt?.engine_state?.socratic?.phase === "ready_to_submit";
  const allLearningStarsEarned = Boolean(assignment?.student_config?.learning_steps?.length && (
    Number(currentLearningStep) >= assignment.student_config.learning_steps.length - 1 &&
    (showLearningSummary || ["awaiting_reflection", "ready_to_submit"].includes(attempt?.engine_state?.socratic?.phase))
  ));
  useEffect(() => {
    if (!loaded || assignment?.tool !== "socratic") return undefined;
    if (previousSubmitReady.current === null) {
      previousSubmitReady.current = submitReady;
      return undefined;
    }
    const becameReady = !previousSubmitReady.current && submitReady;
    previousSubmitReady.current = submitReady;
    if (!becameReady || !allLearningStarsEarned || window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches) return undefined;
    let frame;
    let waitTimer;
    let waited = 0;
    const gatherStars = () => {
      const button = submitButtonRef.current;
      const stars = document.querySelectorAll(".student-learning-progress .student-learning-star");
      if (!button || !stars.length) return;
      if (Array.from(stars).some((star) => !star.classList.contains("is-earned")) && waited < GAUGE_BEFORE_STAR_MS + STAR_FLIGHT_MS + STAR_POP_MS + 200) {
        waited += 100;
        waitTimer = window.setTimeout(gatherStars, 100);
        return;
      }
      button.scrollIntoView?.({ block: "nearest", behavior: "instant" });
      const target = button.getBoundingClientRect();
      const targetX = target.left + target.width / 2;
      const targetY = target.top + target.height / 2;
      const positions = Array.from(stars, (star, index) => {
        const rect = star.getBoundingClientRect();
        const x = Math.min(window.innerWidth - 35, Math.max(35, rect.left + rect.width / 2));
        const y = Math.min(window.innerHeight - 35, Math.max(35, rect.top + rect.height / 2));
        return { x, y, dx: targetX - x, dy: targetY - y, delay: index * 95 };
      });
      setSubmitStarFinale(positions);
    };
    frame = window.requestAnimationFrame(gatherStars);
    return () => {
      window.cancelAnimationFrame(frame);
      window.clearTimeout(waitTimer);
    };
  }, [loaded, assignment?.tool, submitReady, allLearningStarsEarned]);
  useEffect(() => {
    if (!submitStarFinale) return undefined;
    const timer = window.setTimeout(() => setSubmitStarFinale(null), SUBMIT_STAR_FINALE_MS);
    return () => window.clearTimeout(timer);
  }, [submitStarFinale]);
  useEffect(() => {
    if (unlockingStepIndex === null) return undefined;
    const timer = window.setTimeout(() => setUnlockingStepIndex(null), STEP_UNLOCK_MS);
    return () => window.clearTimeout(timer);
  }, [unlockingStepIndex]);
  useEffect(() => {
    const list = learningPathRef.current;
    const current = list?.querySelector('[aria-current="step"]');
    if (!current) return;
    list.scrollTop = Math.max(0, current.offsetTop - list.offsetTop - (list.clientHeight - current.clientHeight) / 2);
  }, [currentLearningStep, assignment?.id, attempt?.id]);
  useEffect(() => {
    let active = true;
    setLoaded(false);
    setAssignment(null);
    setAttempt(null);
    setUnlockingStepIndex(null);
    setNewReplyIndex(null);
    setMaterials([]);
    setMaterialError("");
    setSelectedEvidence(null);
    setShowLearningSummary(false);
    setFinalFeedbackBusy(false);
    setSocraticGuideOpen(false);
    pending.current = null;
    setIntentConfirmation("");
    if (preview) {
      setAssignment(preview.assignment);
      setAttempt(null);
      setLoaded(true);
      return () => { active = false; };
    }
    Promise.all([
      api(`/platform/assignments/${id}`),
      api(`/platform/assignments/${id}/attempt`),
    ])
      .then(([a, t]) => {
        if (active) {
          setAssignment(a);
          setAttempt(t);
          setSocraticGuideOpen(false);
          setLoaded(true);
        }
      })
      .catch((e) => active && setError(e.message));
    return () => {
      active = false;
    };
  }, [id, preview]);
  useEffect(() => {
    if (assignment?.tool !== "socratic") return;
    let active = true;
    setMaterialsLoading(true);
    api(`/platform/assignments/${id}/materials`)
      .then((result) => { if (active) setMaterials(result.materials || []); })
      .catch((failure) => { if (active) setMaterialError(failure.message); })
      .finally(() => { if (active) setMaterialsLoading(false); });
    return () => { active = false; };
  }, [id, assignment?.tool]);
  useEffect(() => () => {
    if (materialPreview?.url) URL.revokeObjectURL(materialPreview.url);
  }, [materialPreview?.url]);
  useEffect(() => {
    if (!attempt) return;
    if (assignment?.tool === "socratic" && attempt.messages?.length === 1 && !outgoingMessage) {
      if (messagesRef.current) messagesRef.current.scrollTop = 0;
      return;
    }
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [assignment?.tool, attempt?.messages?.length, outgoingMessage]);
  useEffect(() => {
    if (busy || !focusComposerAfterReply.current) return;
    focusComposerAfterReply.current = false;
    const input = inputRef.current;
    if (!input || input.disabled) return;
    input.focus({ preventScroll: true });
    input.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [busy, attempt?.messages?.length]);
  useEffect(() => {
    if (!showLearningSummary && attempt?.engine_state?.socratic?.phase !== "awaiting_reflection") return;
    summaryFormRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    summaryInputRef.current?.focus({ preventScroll: true });
  }, [showLearningSummary, attempt?.engine_state?.socratic?.phase]);
  useEffect(() => {
    if (!generationStartedAt) return;
    const update = () =>
      setGenerationSeconds((Date.now() - generationStartedAt) / 1000);
    update();
    const timer = window.setInterval(update, 100);
    return () => window.clearInterval(timer);
  }, [generationStartedAt]);
  useEffect(() => {
    if (newReplyIndex === null || unlockingStepIndex !== null) return undefined;
    const timer = window.setTimeout(() => setNewReplyIndex(null), 3500);
    return () => window.clearTimeout(timer);
  }, [newReplyIndex, unlockingStepIndex]);
  useEffect(() => {
    if (unlockingStepIndex !== null || newReplyIndex === null || !attempt?.messages?.[newReplyIndex]) return;
    const divider = messagesRef.current?.querySelector(".socratic-step-divider.is-new-step");
    if (!divider || !messagesRef.current) return;
    messagesRef.current.scrollTop += divider.getBoundingClientRect().top - messagesRef.current.getBoundingClientRect().top - 12;
  }, [unlockingStepIndex, newReplyIndex, attempt?.messages?.length]);
  useEffect(() => {
    setSelectedEvidence(null);
  }, [attempt?.engine_state?.sources]);
  async function downloadMaterial(material) {
    setMaterialBusy(material.document_id);
    setMaterialBusyAction("download");
    setMaterialError("");
    try {
      const response = await fetch(`/api/platform/assignments/${id}/materials/${encodeURIComponent(material.document_id)}/download`, {
        headers: { Authorization: `Bearer ${session()?.access_token || ""}` },
      });
      if (!response.ok) throw new Error("The original file is unavailable. Please ask your instructor to upload it again.");
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = material.title;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (failure) {
      setMaterialError(failure.message);
    } finally {
      setMaterialBusy(null);
      setMaterialBusyAction(null);
    }
  }
  async function previewMaterial(material, focusPage = null, focusTerm = "") {
    if (!material.original_available || materialBusy) return;
    if (materialPreview?.document_id === material.document_id && materialPreview.url) {
      setMaterialPreview((current) => ({ ...current, focusPage, focusTerm }));
      setSelectedEvidence(null);
      return;
    }
    setMaterialBusy(material.document_id);
    setMaterialBusyAction("view");
    setMaterialError("");
    try {
      const response = await fetch(`/api/platform/assignments/${id}/materials/${encodeURIComponent(material.document_id)}/download`, {
        headers: { Authorization: `Bearer ${session()?.access_token || ""}` },
      });
      if (!response.ok) throw new Error("The original file is unavailable. Please ask your instructor to upload it again.");
      const blob = await response.blob();
      const type = blob.type.toLowerCase();
      const name = material.title.toLowerCase();
      let previewType = "unavailable";
      if (type === "application/pdf" && name.endsWith(".pdf") && (await blob.slice(0, 5).text()) === "%PDF-") {
        previewType = "pdf";
      } else if (type === "text/html" && [".html", ".htm"].some((extension) => name.endsWith(extension))) {
        previewType = "html";
      } else if (type.startsWith("image/") && !type.includes("svg")) {
        previewType = "image";
      } else if (type === "text/plain") {
        previewType = "text";
      }
      setMaterialPreview({ document_id: material.document_id, title: material.title, type: previewType,
        focusPage, focusTerm,
        blob: previewType === "pdf" ? blob : null,
        url: previewType === "unavailable" ? null : URL.createObjectURL(blob) });
      setMaterialZoom(100);
      setSelectedEvidence(null);
      setChatExpanded(false);
    } catch (failure) {
      setMaterialError(failure.message);
    } finally {
      setMaterialBusy(null);
      setMaterialBusyAction(null);
    }
  }
  function canViewOriginal(source) {
    return Boolean(source?.document_id && materials.some((material) =>
      material.document_id === source.document_id && material.original_available));
  }
  function viewOriginalSource(source, focusTerm = "") {
    const material = materials.find((item) => item.document_id === source.document_id);
    if (material?.original_available) previewMaterial(material, sourcePageNumber(source), focusTerm);
  }
  async function openCourseReference(phrase, preferredSource) {
    setMaterialError("");
    const query = new URLSearchParams({ phrase });
    if (preferredSource?.document_id) query.set("document_id", preferredSource.document_id);
    try {
      const location = await api(`/platform/assignments/${id}/material-reference?${query}`);
      viewOriginalSource(location, /^page\s+\d+$/i.test(phrase) ? "" : phrase);
    } catch (failure) {
      setMaterialError(failure.message || "That section was not found in the selected materials.");
    }
  }
  const conceptCheckId =
    attempt?.engine_state?.socratic?.concept_check?.id || null;
  useEffect(() => {
    setSelectedConceptOption(null);
    setConceptCheckHintVisible(false);
  }, [conceptCheckId]);
  useEffect(() => {
    document.body.classList.toggle(
      "evidence-workspace-open",
      Boolean(selectedEvidence),
    );
    return () => document.body.classList.remove("evidence-workspace-open");
  }, [selectedEvidence]);
  useEffect(() => {
    document.body.classList.toggle(
      "socratic-workspace-open",
      assignment?.tool === "socratic",
    );
    return () => document.body.classList.remove("socratic-workspace-open");
  }, [assignment?.tool]);
  useEffect(() => {
    if (!restrictClipboard) return undefined;
    const blockClipboard = event => event.preventDefault();
    document.addEventListener("copy", blockClipboard, true);
    document.addEventListener("paste", blockClipboard, true);
    return () => {
      document.removeEventListener("copy", blockClipboard, true);
      document.removeEventListener("paste", blockClipboard, true);
    };
  }, [restrictClipboard]);
  useEffect(() => {
    if (assignment?.tool !== "reflections") return;
    let active = true;
    const refresh = () =>
      api(`/platform/assignments/${id}/attempt`)
        .then((value) => {
          if (active) setAttempt(value);
        })
        .catch((e) => {
          if (active) setError(e.message);
        });
    window.addEventListener("focus", refresh);
    return () => {
      active = false;
      window.removeEventListener("focus", refresh);
    };
  }, [id, assignment?.tool]);
  async function perform(path, body, onResult) {
    if (preview) {
      if (path !== "start") return false;
      const result = structuredClone(preview.opening);
      setAttempt(result);
      onResult?.(result);
      return true;
    }
    setBusy(true);
    setError("");
    try {
      const result = path === "messages" && assignment?.tool === "socratic"
        ? await streamApi(`/platform/assignments/${id}/messages/stream`, body, (event) => {
            setProgressEvents((previous) => previous.at(-1)?.stage === event.stage
              ? previous : [...previous, event].slice(-8));
          })
        : await api(`/platform/assignments/${id}/${path}`, { method: "POST", body });
      setAttempt(result);
      onResult?.(result);
      return true;
    } catch (e) {
      if (e.code === "socratic_intent_confirmation") {
        setIntentConfirmation(e.message);
      } else if (path === "complete" && body?.sharing_choice === "saved_preference" && e.status === 428) {
        setConsentOpen(true);
      } else {
        setError(e.message);
      }
      return false;
    } finally {
      setBusy(false);
    }
  }
  async function submitWithConsent(choice = "saved_preference") {
    const submitted = await perform("complete", {
      sharing_choice: choice,
      ...(choice === "saved_preference" ? {} : { sharing_notice_version: "learninglab-course-materials-v1" }),
    });
    if (submitted) {
      setConsentComplete(true);
      setConsentOpen(true);
    }
  }
  function closeSocraticGuide() {
    setSocraticGuideOpen(false);
  }
  async function startAssignment() {
    await perform("start");
  }
  async function advanceLearningStep() {
    const previousMessageCount = attempt?.messages?.length || 0;
    const nextStepIndex = activeLearningStep + 1;
    setNewReplyIndex(null);
    await perform("next-step", {}, (result) => {
      if (result.engine_state?.socratic?.learning_step_index === nextStepIndex &&
          !window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches) {
        setUnlockingStepIndex(nextStepIndex);
      }
      const replyIndex = (result.messages?.length || 0) - 1;
      if (replyIndex >= previousMessageCount && result.messages[replyIndex]?.role === "assistant") {
        setNewReplyIndex(replyIndex);
      }
    });
  }
  async function returnToTutorQuestion() {
    const previousMessageCount = attempt?.messages?.length || 0;
    setNewReplyIndex(null);
    await perform("resume-question", {}, (result) => {
      const replyIndex = (result.messages?.length || 0) - 1;
      if (replyIndex >= previousMessageCount && result.messages[replyIndex]?.role === "assistant") {
        setNewReplyIndex(replyIndex);
      }
    });
  }
  async function send(e) {
    e.preventDefault();
    if (!intentConfirmation) await sendMessage(message.trim());
  }
  async function confirmMessageIntent() {
    if (busy || !pending.current || pending.current.message !== message.trim()) return;
    pending.current.intent_confirmed = true;
    setIntentConfirmation("");
    await sendMessage(message.trim());
  }
  async function sendMessage(
    text,
    clarificationIndex = null,
    conceptCheckOption = null,
    clarificationText = false,
  ) {
    if (!text || busy) return;
    const fromComposer =
      clarificationIndex === null &&
      conceptCheckOption === null &&
      !clarificationText &&
      message.trim() === text;
    if (
      !pending.current ||
      pending.current.message !== text ||
      (pending.current.clarification_index ?? null) !== clarificationIndex ||
      Boolean(pending.current.clarification_text) !== clarificationText ||
      (pending.current.concept_check_option ?? null) !== conceptCheckOption
    )
      pending.current = {
        message: text,
        request_id: crypto.randomUUID(),
        ...(clarificationIndex !== null
          ? { clarification_index: clarificationIndex }
          : {}),
        ...(clarificationText ? { clarification_text: true } : {}),
        ...(conceptCheckOption !== null
          ? { concept_check_option: conceptCheckOption }
          : {}),
      };
    const startedAt = Date.now();
    if (clarificationIndex !== null || clarificationText) {
      setOutgoingMessage({ role: "user", content: text, isClarification: true });
    } else {
      setOutgoingMessage({
        role: "user",
        content: text,
        created_at: new Date(startedAt).toISOString(),
      });
    }
    if (fromComposer) setMessage("");
    focusComposerAfterReply.current = true;
    setNewReplyIndex(null);
    setGenerationStartedAt(startedAt);
    setGenerationSeconds(0);
    setProgressEvents([]);
    setLastGenerationSeconds(null);
    let awaitingClarification = false;
    const sent = await perform("messages", pending.current, (result) => {
      awaitingClarification = Boolean(
        result.engine_state?.socratic?.pending_clarification?.inline,
      );
      const replyIndex = (result.messages?.length || 0) - 1;
      if (!awaitingClarification && result.messages?.[replyIndex]?.role === "assistant") {
        setNewReplyIndex(replyIndex);
      }
    });
    setOutgoingMessage(null);
    setLastGenerationSeconds(sent && !awaitingClarification ? (Date.now() - startedAt) / 1000 : null);
    setGenerationStartedAt(null);
    if (sent) {
      setMessage("");
      if (clarificationText) setClarificationDraft("");
      pending.current = null;
    } else if (fromComposer) {
      setMessage(message);
    }
  }
  async function submitConceptCheck(optionIndex) {
    if (busy) return;
    setSelectedConceptOption(optionIndex);
    const option = attempt?.engine_state?.socratic?.concept_check?.options?.[optionIndex];
    if (!option) return;
    if (pending.current?.concept_check_option !== optionIndex) {
      pending.current = {
        message: option.text,
        request_id: crypto.randomUUID(),
        concept_check_option: optionIndex,
      };
    }
    if (await perform("messages", pending.current)) pending.current = null;
  }
  async function finishLearningSummary(event) {
    event.preventDefault();
    const summary = studentReflection.trim();
    if (!summary || busy) return;
    if (
      !reflectionPending.current ||
      reflectionPending.current.summary !== summary
    )
      reflectionPending.current = { summary, request_id: crypto.randomUUID() };
    const startedAt = Date.now();
    setFinalFeedbackBusy(true);
    setGenerationStartedAt(startedAt);
    setGenerationSeconds(0);
    try {
      const sent = await perform("reflection", reflectionPending.current);
      setLastGenerationSeconds(sent ? (Date.now() - startedAt) / 1000 : null);
      if (sent) {
        setStudentReflection("");
        reflectionPending.current = null;
      }
    } finally {
      setGenerationStartedAt(null);
      setFinalFeedbackBusy(false);
    }
  }
  async function updateStepFeedback() {
    const summary = attempt?.engine_state?.socratic?.completion_summary?.student_reflection;
    if (!summary || busy) return;
    setFinalFeedbackBusy(true);
    setGenerationStartedAt(Date.now());
    setGenerationSeconds(0);
    try {
      await perform("reflection", { summary, request_id: crypto.randomUUID(), regenerate_feedback: true });
    } finally {
      setGenerationStartedAt(null);
      setFinalFeedbackBusy(false);
    }
  }
  function clampEvidenceWidth(width) {
    return Math.min(Math.max(320, width), maximumEvidenceWidth());
  }
  function startEvidenceResize(event) {
    if (window.innerWidth <= 760) return;
    evidenceResize.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startWidth: evidenceWidth,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
    document.body.classList.add("is-resizing-evidence");
  }
  function resizeEvidence(event) {
    const resize = evidenceResize.current;
    if (!resize || resize.pointerId !== event.pointerId) return;
    setEvidenceWidth(
      clampEvidenceWidth(resize.startWidth + resize.startX - event.clientX),
    );
  }
  function stopEvidenceResize(event) {
    if (evidenceResize.current?.pointerId !== event.pointerId) return;
    evidenceResize.current = null;
    document.body.classList.remove("is-resizing-evidence");
  }
  function resizeEvidenceWithKeyboard(event) {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    if (event.key === "Home") setEvidenceWidth(320);
    else if (event.key === "End")
      setEvidenceWidth(clampEvidenceWidth(window.innerWidth));
    else
      setEvidenceWidth((width) =>
        clampEvidenceWidth(width + (event.key === "ArrowLeft" ? 24 : -24)),
      );
  }
  if (!loaded)
    return (
      <>
        <Link to="/student">← Dashboard</Link>
        <Notice error={error} />
        {!error && <p>Opening assignment…</p>}
      </>
    );
  const tool = TOOLS[assignment.tool],
    completed = attempt?.status === "completed",
    state = attempt?.engine_state || {};
  const socratic = state.socratic || {};
  const debate = state.debate || {};
  const learningDetour = socratic.learning_detour?.question ? socratic.learning_detour : null;
  const inlineClarification = socratic.pending_clarification?.inline
    ? socratic.pending_clarification
    : null;
  const conceptCheck = socratic.concept_check || null;
  const thinkingStep =
    assignment.tool === "socratic" && socratic.conversation_status !== "paused"
      ? socratic.next_thinking_step || nextQuestion(attempt?.messages)
      : "";
  const keywords = socratic.keywords?.length
    ? socratic.keywords
    : socratic.active_concept
      ? [socratic.active_concept]
      : [];
  const latestAssistantIndex = attempt?.messages
    ? attempt.messages.findLastIndex((item) => item.role === "assistant")
    : -1;
  const pendingClarificationMessageIndex = outgoingMessage?.isClarification
    ? attempt.messages.findLastIndex((item) => item.role === "user" && !item.tutoring_guardrail)
    : -1;
  const stepBoundaries = assignment.tool === "socratic" && attempt?.messages
    ? attempt.messages.map((item) => learningStepBoundary(item, assignment.student_config?.learning_steps))
    : [];
  const hasDiscussedCurrentStep = attempt?.messages?.slice(socratic.step_started_at_message_count || 0)
    .some((item) => item.role === "user" && !item.tutoring_guardrail);
  const learningStepCount = assignment.student_config?.learning_steps?.length || 0;
  const activeLearningStep = Math.min(Math.max(Number(socratic.learning_step_index) || 0, 0), Math.max(learningStepCount - 1, 0));
  const stepReady = socratic.step_readiness?.step_index === activeLearningStep && socratic.step_readiness?.ready === true;
  const minimumStepQuestions = assignment.student_config?.minimum_step_questions ?? 1;
  const stepQuestionCount = currentStepQuestionCount(attempt?.messages, socratic.step_started_at_message_count);
  const missionObjectives = assignment.student_config?.learning_steps?.[activeLearningStep]?.objectives || [];
  const savedObjectives = socratic.objective_progress?.[String(activeLearningStep)];
  const objectiveMode = missionObjectives.length > 0;
  const objectivesMet = objectiveMode && JSON.stringify(savedObjectives?.objectives) === JSON.stringify(missionObjectives)
    && missionObjectives.every((_, index) => savedObjectives?.met?.[String(index)]?.quote && savedObjectives?.met?.[String(index)]?.reason);
  const missionCanContinue = objectiveMode ? objectivesMet : stepReady && stepQuestionCount >= minimumStepQuestions;
  const stepActionDisabled = busy || socratic.phase !== "teaching" ||
    Boolean(socratic.pending_clarification || socratic.concept_check) ||
    !hasDiscussedCurrentStep || (objectiveMode ? !objectivesMet : stepQuestionCount < minimumStepQuestions);
  const showStepAction = !learningDetour && missionCanContinue &&
    hasDiscussedCurrentStep && !completed && !showLearningSummary && socratic.phase === "teaching" &&
    !busy && !socratic.pending_clarification && !socratic.concept_check;
  const continueFromStep = () => setDifficultyOpen(true);
  const saveDifficultyAndContinue = async (difficulty) => {
    if (busy) return;
    const saved = await perform("step-difficulty", { step_index: activeLearningStep, difficulty });
    if (!saved) return;
    setDifficultyOpen(false);
    if (activeLearningStep < learningStepCount - 1) {
      advanceLearningStep();
    } else {
      setShowLearningSummary(true);
    }
  };
  const finalLearningStepFinished = Boolean(attempt && learningStepCount && activeLearningStep === learningStepCount - 1 && (
    showLearningSummary || attempt.status === "completed" || ["awaiting_reflection", "ready_to_submit"].includes(socratic.phase)
  ));
  const completedLearningSteps = attempt ? Math.min(learningStepCount, activeLearningStep + Number(finalLearningStepFinished || objectivesMet)) : 0;
  const socraticTourSteps = SOCRATIC_TOUR_STEPS.filter((step) =>
    (!conceptCheck || step.demo) &&
    (learningStepCount || (step.selector !== '[data-socratic-tour="learning-path"]' && step.demo !== "continue"))
  );
  const milestone =
    assignment.student_config?.module_type === "milestone_based";
  return (
    <>
      {difficultyOpen && <StepDifficultyDialog busy={busy} error={error}
        stepTitle={assignment.student_config?.learning_steps?.[activeLearningStep]?.title}
        onChoose={saveDifficultyAndContinue} onClose={() => setDifficultyOpen(false)} />}
      {consentOpen && <ImprovementConsentDialog busy={busy} complete={consentComplete} error={error} onChoose={submitWithConsent} onClose={() => setConsentOpen(false)} />}
      {submitStarFinale && createPortal(<div className="student-submit-finale" role="status" aria-label="All learning stars earned">
        {submitStarFinale.map((star, index) => <span className="student-submit-flying-star" aria-hidden="true" key={index} style={{
          left: `${star.x}px`, top: `${star.y}px`, "--submit-star-dx": `${star.dx}px`, "--submit-star-dy": `${star.dy}px`, "--submit-star-delay": `${star.delay}ms`,
        }}><StarMedal /></span>)}
        <strong>All missions complete!</strong>
      </div>, document.body)}
      {unlockingStepIndex !== null && createPortal(
        <div className="student-unlock-celebration" style={STEP_UNLOCK_STYLE} role="status" aria-label="Mission unlocked">
          <span className="student-unlock-sparkles" aria-hidden="true">✦ ✧ ✦</span>
          <StepPadlock />
          <strong>Mission {String(activeLearningStep + 1).padStart(2, "0")} unlocked!</strong>
        </div>, document.body,
      )}
      {!preview && <Link className="back" to="/student">
        ← Dashboard
      </Link>}
      <div className="page-heading">
        <div>
          <p className="context">{tool.name}</p>
          <h1>{assignment.title}</h1>
          <p className="student-session-identity" aria-label="Student name">
            Student: <strong>{studentName}</strong>
          </p>
          <p>
            {assignment.due_at
              ? `Due ${date(assignment.due_at)}`
              : "Work at your own pace"}
          </p>
          {restrictClipboard && <p className="help">Copy and paste are disabled on this assignment page.</p>}
        </div>
        <Badge value={attempt?.status || "not_started"} />
      </div>
      <Notice error={error} />
      <div
        className={`workspace-grid${assignment.tool === "socratic" ? " socratic-workspace" : ""}${materialPreview ? " material-preview-open" : ""}${selectedEvidence ? " evidence-open" : ""}${chatExpanded ? " chat-expanded" : ""}${conceptCheck ? " concept-check-active" : ""}`}
        style={
          selectedEvidence
            ? { "--evidence-drawer-width": `${evidenceWidth}px` }
            : undefined
        }
      >
        <aside className={`assignment-info${assignment.tool === "socratic" ? " socratic-assignment-info" : ""}`}>
          {assignment.tool === "socratic" ? (
              <section className="student-course-materials student-materials-intro" data-socratic-tour="materials" aria-labelledby="student-course-materials-title">
                <div className="student-section-heading">
                  <div>
                    <div className="student-materials-title-row">
                      <h2 id="student-course-materials-title">Course materials</h2>
                      {materials.length > 0 && <span className="student-materials-reading-cue">Recommended: read these materials before chatting</span>}
                    </div>
                  </div>
                  {materials.length > 0 && <span className="student-section-count">{materials.length} {materials.length === 1 ? "file" : "files"}</span>}
                </div>
                {materialError && <p className="help" role="alert">{materialError}</p>}
                {materialsLoading ? <p className="help" role="status">Loading course materials…</p> : materials.length ? <ul>
                  {materials.map((material) => <li key={material.document_id}>
                    <span className="student-material-icon" aria-hidden="true">▤</span>
                    <span className="student-material-name" title={material.title}>{material.title}</span>
                    {material.original_available && <button type="button" className="compact student-material-view"
                      aria-label={`View ${material.title}`}
                      onClick={() => previewMaterial(material)} disabled={materialBusy === material.document_id}>
                      {materialBusy === material.document_id && materialBusyAction === "view" ? "Opening…" : "View"}
                    </button>}
                    {material.original_available ? <button
                      type="button"
                      className="compact student-material-download"
                      aria-label={`${materialBusy === material.document_id && materialBusyAction === "download" ? "Downloading" : "Download"} ${material.title}`}
                      onClick={() => downloadMaterial(material)}
                      disabled={materialBusy === material.document_id}
                    >{materialBusy === material.document_id && materialBusyAction === "download" ? "Downloading…" : "↓ Download"}</button>
                      : <span className="student-material-unavailable">Original file unavailable</span>}
                  </li>)}
                </ul> : !materialError && <p className="help">No published documents are available.</p>}
              </section>
          ) : (
            <div>
              <h2>Your assignment</h2>
              <div className="prose">
                <Markdown>{assignment.instructions || "Follow the prompts in this learning activity."}</Markdown>
              </div>
            </div>
          )}
          {assignment.tool === "socratic" && (
            <>
              {assignment.student_config?.learning_steps?.length > 0 && (
                <section className="student-learning-path" data-socratic-tour="learning-path" aria-labelledby="student-learning-path-title">
                  <div className="student-section-heading">
                    <h3 id="student-learning-path-title">Your learning path</h3>
                    <span className="student-section-count">{learningStepCount} steps</span>
                  </div>
                  <LearningPathProgress completed={completedLearningSteps} total={learningStepCount} stage={activeLearningStep + 1} started={Boolean(attempt)} />
                  <ol ref={learningPathRef} role="list" aria-label="Learning path steps" tabIndex={0}>
                    {assignment.student_config.learning_steps.map((step, index) => {
                      const completed = attempt && (index < activeLearningStep || (finalLearningStepFinished && index === activeLearningStep));
                      const current = (!attempt && index === 0) || (attempt && attempt.status !== "completed" && !finalLearningStepFinished && index === activeLearningStep);
                      const completedWithSupport = socratic.step_check_results?.some((result) => result.step_index === index && result.status === "continued_with_support");
                      const unlocking = current && index === unlockingStepIndex;
                      return (
                        <li key={`${index}-${step.title}`} className={`${current ? "is-current" : completed ? "is-completed" : "is-locked"}${unlocking ? " is-unlocking" : ""}`} aria-current={current ? "step" : undefined}
                          style={unlocking ? STEP_UNLOCK_STYLE : undefined}>
                          <span className="student-step-number" aria-hidden="true">{index + 1}</span>
                          <div className="student-step-topline">
                            <span className="student-step-chapter">Mission {String(index + 1).padStart(2, "0")}</span>
                            {current ? unlocking
                              ? <span className="student-step-lock-status" role="img" aria-label="Unlocking current step"><StepPadlock /></span>
                              : <span className="student-step-active-label">Current step</span>
                              : completed ? <span className="student-step-star" role="img" aria-label={completedWithSupport ? "Completed with support" : "Completed step"}><StarMedal /></span>
                                : <span className="student-step-lock-status" role="img" aria-label="Locked until the previous step is complete"><StepPadlock /></span>}
                          </div>
                          {(current || completed) && <>
                            <div className="student-step-title">
                              <strong>{step.title}</strong>
                            </div>
                            <span className="student-step-goal">{step.goal}</span>
                          </>}
                          {(current || completed) && <MissionObjectiveProgress compact objectives={step.objectives}
                            saved={socratic.objective_progress?.[String(index)]} mission={index + 1}
                            reviewing={current && Boolean(outgoingMessage)} />}
                        </li>
                      );
                    })}
                  </ol>
                </section>
              )}

              {assignment.student_config?.keyword_glossary?.length > 0 && (
                <section
                  className="student-keyword-glossary"
                  aria-labelledby="student-keyword-glossary-title"
                >
                  <h3 id="student-keyword-glossary-title">Key concepts</h3>
                  <p className="help">
                    Review these instructor-approved terms before you begin.
                  </p>
                  <dl>
                    {assignment.student_config.keyword_glossary.map((entry) => (
                      <div key={entry.keyword}>
                        <dt>{entry.keyword}</dt>
                        <dd>{entry.definition}</dd>
                      </div>
                    ))}
                  </dl>
                </section>
              )}
            </>
          )}
          {assignment.tool === "debate" && (
            <>
              {attempt?.messages?.[0]?.content?.trim() !==
                assignment.student_config.scenario.trim() && (
                <>
                  <h3>Scenario</h3>
                  <div className="prose">
                    <Markdown>{assignment.student_config.scenario}</Markdown>
                  </div>
                </>
              )}
              <p className="help">
                Stage: {debate.stage === "take_a_position" ? "Take a position" :
                  debate.stage === "test_your_position" ? "Test your position" :
                    debate.stage === "respond_to_challenge" ? "Respond to counterarguments" :
                      debate.stage === "final_reflection" ? "Final reflection" :
                        debate.stage === "final_reflection_complete" ? "Ready to submit" : "Debate"} · {debate.student_turns || 0} of {assignment.student_config.minimum_messages} required responses
              </p>
            </>
          )}
          {assignment.tool === "reflections" && (
            <p className="help">
              {milestone
                ? "Submit your milestone reflection to complete this assignment."
                : "Reflect on the prompts, then finish the session to receive your evaluation."}
            </p>
          )}
          {assignment.tool === "student-agent" && (
            <>
              <h3>{assignment.student_config.topic_name}</h3>
              <ul className="resources">
                {assignment.student_config.resources.map((r, i) => (
                  <li key={i}>
                    <a href={r.url} target="_blank" rel="noreferrer">
                      {r.title}
                    </a>
                  </li>
                ))}
              </ul>
              <p className="help">
                Work through reading, discussion, and practice. Complete the
                assignment at wrap-up.
              </p>
            </>
          )}
          {attempt && !completed && assignment.tool !== "reflections" && (
            <div className={assignment.tool === "socratic" ? `student-finish-card${socratic.phase === "ready_to_submit" ? " is-ready" : ""}` : undefined}>
              <p className="saved-note">
                Progress is saved after each response. You can return to your
                dashboard at any time.
              </p>
              {!milestone && (
                <div>
                <button
                  ref={submitButtonRef}
                  className={assignment.tool === "socratic" && socratic.phase === "ready_to_submit"
                    ? `submit-assignment-ready${submitStarFinale ? " is-charging" : ""}`
                    : "secondary"}
                  disabled={
                    busy ||
                    Boolean(submitStarFinale) ||
                    (assignment.tool === "socratic" &&
                      socratic.phase !== "ready_to_submit") ||
                    (assignment.tool === "debate" &&
                      debate.phase !== "ready_to_submit")
                  }
                  onClick={() => assignment.tool === "socratic" ? submitWithConsent() : perform("complete")}
                >
                  {assignment.tool === "socratic"
                    ? "Submit assignment"
                    : assignment.tool === "reflections"
                      ? "Finish reflection & evaluate"
                      : "Mark assignment complete"}
                </button>
                </div>
              )}
            </div>
          )}
        </aside>
        {materialPreview && <aside className="material-preview" aria-label={`Course material preview: ${materialPreview.title}`}>
          <header className="material-preview-header">
            <div><span>Original course document</span><h2>{materialPreview.title}</h2></div>
            <div className="material-preview-actions">
              <button type="button" className="compact material-preview-download" disabled={materialBusy === materialPreview.document_id}
                onClick={() => downloadMaterial(materialPreview)}>Download</button>
              <button type="button" className="compact material-preview-close" onClick={() => setMaterialPreview(null)}>Close document</button>
            </div>
          </header>
          {materialPreview.type !== "unavailable" && <div className="material-preview-zoom" role="group" aria-label="Course material zoom">
            <button type="button" className="secondary compact" aria-label="Zoom out course material"
              disabled={materialZoom <= 75} onClick={() => setMaterialZoom((zoom) => Math.max(75, zoom - 25))}>−</button>
            <output aria-label="Course material zoom level">{materialZoom}%</output>
            <button type="button" className="secondary compact" aria-label="Zoom in course material"
              disabled={materialZoom >= 200} onClick={() => setMaterialZoom((zoom) => Math.min(200, zoom + 25))}>+</button>
            <button type="button" className="quiet compact" disabled={materialZoom === 100}
              onClick={() => setMaterialZoom(100)}>Reset zoom</button>
          </div>}
          {materialPreview.type === "pdf" && <div className="material-preview-viewport">
            <PdfMaterialPreview blob={materialPreview.blob} title={materialPreview.title}
              focusPage={materialPreview.focusPage} focusTerm={materialPreview.focusTerm} zoom={materialZoom} />
          </div>}
          {["html", "text"].includes(materialPreview.type) && <div className="material-preview-viewport">
            <iframe title={materialPreview.title} src={materialPreview.url} sandbox=""
              style={{ transform: `scale(${materialZoom / 100})`, transformOrigin: "top left",
                width: `${10000 / materialZoom}%`, height: `${10000 / materialZoom}%` }} />
          </div>}
          {materialPreview.type === "image" && <div className="material-preview-image"><img src={materialPreview.url}
            alt={materialPreview.title} style={{ width: `${materialZoom}%`, maxWidth: "none" }} /></div>}
          {materialPreview.type === "unavailable" && <p className="material-preview-unavailable">This file cannot be displayed in the browser. Use Download to open the original document in a compatible app.</p>}
          <p className="material-preview-note">This is the instructor's original uploaded file, not extracted text.</p>
        </aside>}
        <section className="chat-panel" aria-label={`${tool.name} assignment`}>
          <div className="chat-heading">
            <span className="tool-mark" style={{ "--tool-color": tool.color }}>
              {tool.short}
            </span>
            <div className="chat-heading-copy">
              <div className="chat-heading-title">
                <h2>{tool.name}</h2>
              </div>
              <p>
                {state.phase_label ||
                  (state.total_questions
                    ? `Question ${Math.min((state.question_index || 0) + 1, state.total_questions)} of ${state.total_questions}`
                    : tool.description)}
              </p>
            </div>
            {assignment.tool === "socratic" && (
              <div className="chat-heading-actions">
                <button
                  type="button"
                  className="compact socratic-guide-toggle"
                  aria-pressed={socraticGuideOpen}
                  onClick={() => {
                    if (socraticGuideOpen) closeSocraticGuide();
                    else {
                      setSelectedEvidence(null);
                      setChatExpanded(false);
                      setSocraticTourStep(0);
                      setSocraticGuideOpen(true);
                    }
                  }}
                >
                  Tutorial
                </button>
                {!selectedEvidence && !conceptCheck && (
                <button
                  type="button"
                  className="secondary compact chat-expand-control"
                  aria-pressed={chatExpanded}
                  aria-label={chatExpanded ? "Show assignment" : "Expand chat"}
                  title={chatExpanded ? "Show assignment" : "Expand chat"}
                  onClick={() => setChatExpanded((expanded) => !expanded)}
                >
                  {chatExpanded ? (
                    <svg viewBox="0 0 24 24" aria-hidden="true">
                      <path d="M9 3v6H3M15 3v6h6M9 21v-6H3M15 21v-6h6" />
                    </svg>
                  ) : (
                    <svg viewBox="0 0 24 24" aria-hidden="true">
                      <path d="M9 3H3v6M15 3h6v6M9 21H3v-6M15 21h6v-6" />
                    </svg>
                  )}
                </button>
                )}
              </div>
            )}
          </div>
          {assignment.tool === "reflections" ? (
            <div className="start-state">
              <h2>
                {completed
                  ? "Your reflection is complete."
                  : "Ready when you are."}
              </h2>
              <p>
                Open Reflections in a new tab. Your professor’s settings and
                saved progress are loaded automatically.
              </p>
              <a
                className="button"
                href={`/platform/reflections.html?assignment=${encodeURIComponent(id)}`}
                target="_blank"
                rel="noopener noreferrer"
                onClick={async (event) => {
                  event.preventDefault();
                  const tab = window.open("about:blank", "_blank");
                  if (!tab) {
                    setError("Allow pop-ups to open Reflections, then retry.");
                    return;
                  }
                  tab.opener = null;
                  try {
                    const { code } = await api(
                      `/platform/assignments/${encodeURIComponent(id)}/reflection-launch`,
                      { method: "POST" },
                    );
                    tab.location.replace(
                      `/platform/reflections.html?assignment=${encodeURIComponent(id)}#code=${encodeURIComponent(code)}`,
                    );
                  } catch (error) {
                    tab.close();
                    setError(error.message);
                  }
                }}
              >
                {completed
                  ? "View reflection results"
                  : attempt
                    ? "Resume assignment"
                    : "Start assignment"}
              </a>
            </div>
          ) : !attempt ? (
            <div className="start-state">
              <h2>Ready when you are.</h2>
              <p>
                Your professor’s settings are already loaded. Start to open your
                learning session.
              </p>
              <button disabled={busy} onClick={assignment.tool === "socratic" ? startAssignment : () => perform("start")}>
                {busy ? "Starting…" : "Start assignment"}
              </button>
            </div>
          ) : (
            <>
              <div className="messages" ref={messagesRef} aria-live="polite" aria-busy={busy}>
                {assignment.tool === "socratic" && (materialsLoading || materials.length > 0) && (
                  <section className="socratic-chat-materials" aria-label="Course materials before chatting">
                    <span className="student-panel-kicker">Before you chat</span>
                    <h3>Read your course materials</h3>
                    <p>Read each instructor-selected file at least once before answering the tutor. You can return to these files any time.</p>
                    {materialError && <p className="publish-inline-error" role="alert">{materialError}</p>}
                    {materialsLoading ? <p role="status">Loading course materials…</p> : <ul>
                      {materials.map((material) => <li key={material.document_id}>
                        <span className="student-material-icon" aria-hidden="true">▤</span>
                        <span className="student-material-name" title={material.title}>{material.title}</span>
                        <div className="socratic-chat-material-actions">
                          {material.original_available ? <>
                            <button type="button" className="compact secondary" aria-label={`View ${material.title} in chat`}
                              onClick={() => previewMaterial(material)} disabled={materialBusy === material.document_id}>
                              {materialBusy === material.document_id && materialBusyAction === "view" ? "Opening…" : "View"}
                            </button>
                            <button type="button" className="compact" aria-label={`Download ${material.title} from chat`}
                              onClick={() => downloadMaterial(material)} disabled={materialBusy === material.document_id}>
                              {materialBusy === material.document_id && materialBusyAction === "download" ? "Downloading…" : "↓ Download"}
                            </button>
                          </> : <span className="student-material-unavailable">Original file unavailable</span>}
                        </div>
                      </li>)}
                    </ul>}
                  </section>
                )}
                {attempt.messages.map((m, i) =>
                  assignment.tool === "socratic" && i === newReplyIndex && stepBoundaries[i] && unlockingStepIndex !== null
                    ? null
                    : assignment.tool === "socratic" ? [
                    stepBoundaries[i] && (
                      <div key={`step-divider-${i}`} className={`socratic-step-divider${i === newReplyIndex ? " is-new-step" : ""}`}
                        role="separator" aria-label={`Step ${stepBoundaries[i].index} of ${learningStepCount}: ${stepBoundaries[i].title}`}>
                        <span>Step {stepBoundaries[i].index} of {learningStepCount}</span>
                        <strong>{stepBoundaries[i].title}</strong>
                      </div>
                    ),
                    <SocraticMessage
                      key={i}
                      studentName={studentName}
                      message={i === pendingClarificationMessageIndex
                        ? { ...m, content: `${m.content}\n\nClarification: ${outgoingMessage.content}` }
                        : stepBoundaries[i] ? { ...m, content: stepBoundaries[i].body } : m}
                      latest={i === latestAssistantIndex && !inlineClarification}
                      paused={i === latestAssistantIndex && socratic.conversation_status === "paused"}
                      currentReply={i === latestAssistantIndex && m.role === "assistant"}
                      isNewReply={i === newReplyIndex && m.role === "assistant"}
                      thinkingStep={thinkingStep}
                      keywords={keywords}
                      sources={m.tutoring_guardrail ? [] : m.sources ?? (i === latestAssistantIndex ? state.sources : [])}
                      stepSource={m.step_source || (i === 0
                        ? assignment.student_config?.learning_steps?.[0]?.source
                        : stepBoundaries[i]
                          ? assignment.student_config?.learning_steps?.[stepBoundaries[i].index - 1]?.source
                          : null)}
                      responseSeconds={lastGenerationSeconds}
                      onViewOriginal={viewOriginalSource}
                      canViewOriginal={canViewOriginal}
                      onOpenReference={openCourseReference}
                      canOpenReference={materials.some((material) => material.original_available)}
                    />,
                    i === latestAssistantIndex && m.role === "assistant" && showStepAction && (
                      <div key={`step-action-${i}`} className="socratic-chat-step-action">
                        <button type="button" className="next-learning-step"
                          disabled={stepActionDisabled} onClick={continueFromStep}>
                          {activeLearningStep < learningStepCount - 1
                            ? "Continue to next step" : "Finish conversation and summarize"}
                        </button>
                      </div>
                    ),
                    i === latestAssistantIndex && m.role === "assistant" && learningDetour && !completed && (
                      <div key={`return-to-question-${i}`} className="socratic-chat-return-action">
                        <button type="button" className="compact" disabled={busy}
                          onClick={returnToTutorQuestion}>
                          Back to the original question
                        </button>
                      </div>
                    )
                  ] : (
                    <article className={`message ${m.role}`} key={i}>
                      <span className="message-author">
                        {m.role === "user" ? studentName : tool.name}
                      </span>
                      <div className="prose">
                        <Markdown>{m.content}</Markdown>
                      </div>
                      {assignment.tool === "debate" &&
                        m.role === "assistant" &&
                        i === latestAssistantIndex &&
                        state.sources?.length > 0 && (
                          <div className="message-evidence">
                            <strong>Course evidence</strong>
                            <div>
                              {state.sources.map((source, index) => (
                                <button
                                  type="button"
                                  className="evidence-chip"
                                  key={source.chunk_id || index}
                                  aria-pressed={
                                    selectedEvidence?.chunk_id ===
                                    source.chunk_id
                                  }
                                  aria-controls="evidence-document-drawer"
                                  aria-expanded={
                                    selectedEvidence?.chunk_id ===
                                    source.chunk_id
                                  }
                                  onClick={() =>
                                    setSelectedEvidence((current) =>
                                      current?.chunk_id === source.chunk_id
                                        ? null
                                        : source,
                                    )
                                  }
                                >
                                  {source.title}
                                </button>
                              ))}
                            </div>
                          </div>
                        )}
                    </article>
                  ),
                )}
                {busy && outgoingMessage && !outgoingMessage.isClarification &&
                  (assignment.tool === "socratic" ? (
                    <SocraticMessage
                      message={outgoingMessage}
                      studentName={studentName}
                      isPending
                    />
                  ) : (
                    <article className="message user is-pending">
                      <span className="message-author">
                        {studentName} · Sending…
                      </span>
                      <div className="prose">
                        <Markdown>{outgoingMessage.content}</Markdown>
                      </div>
                    </article>
                  ))}
                {(busy || inlineClarification) && !finalFeedbackBusy &&
                  (assignment.tool === "socratic" ? (
                    <SocraticThinkingMessage
                      elapsedSeconds={
                        generationStartedAt ? generationSeconds : 0
                      }
                      progressEvents={progressEvents}
                      awaitingChoice={Boolean(inlineClarification && !busy)}
                    >
                      {inlineClarification && !completed && !busy && (
                        <div className="intent-confirmation" role="group" aria-label="Clarify your intent">
                          <span className="intent-confirmation-label">Quick check before I answer</span>
                          <p className="intent-confirmation-question">{inlineClarification.question}</p>
                          <div className="intent-confirmation-options">
                            {socratic.clarification_options?.map((option, index) => (
                              <button
                                type="button"
                                className="suggestion-chip"
                                key={index}
                                onClick={() => sendMessage(option.label, index)}
                              >
                                {option.label}
                              </button>
                            ))}
                          </div>
                          <form className="intent-confirmation-form" onSubmit={(event) => {
                            event.preventDefault();
                            sendMessage(clarificationDraft.trim(), null, null, true);
                          }}>
                            <label htmlFor="clarification-response">Type your answer or tell me what you meant</label>
                            <div>
                              <input id="clarification-response" value={clarificationDraft} maxLength={2000}
                                onChange={(event) => setClarificationDraft(event.target.value)}
                                placeholder="Answer the question or clarify your intent…" />
                              <button type="submit" className="compact" disabled={!clarificationDraft.trim()}>Continue</button>
                            </div>
                          </form>
                        </div>
                      )}
                    </SocraticThinkingMessage>
                  ) : (
                    <GenerationStatus
                      title={TOOLS[assignment.tool]?.name || "LearningLab"}
                      message="Working on your response…"
                      messageCard
                    />
                  ))}
                <div ref={endRef} />
              </div>
              {!completed && assignment.tool === "student-agent" && (
                <div className="tutor-controls">
                  {state.nav?.map((n) => (
                    <button
                      key={n.id}
                      disabled={busy || !n.unlocked || n.current}
                      className="secondary compact"
                      onClick={() =>
                        perform("actions", {
                          action: "navigate",
                          value: n.id,
                          request_id: crypto.randomUUID(),
                        })
                      }
                    >
                      {n.label}
                    </button>
                  ))}
                  {state.awaiting_scenario && (
                    <div>
                      <p>Choose a practice scenario:</p>
                      {state.practice_options?.map((s) => (
                        <button
                          className="secondary compact"
                          key={s}
                          disabled={busy}
                          onClick={() =>
                            perform("actions", {
                              action: "scenario",
                              value: s,
                              request_id: crypto.randomUUID(),
                            })
                          }
                        >
                          {s}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}
              {assignment.tool === "socratic" &&
                socratic.clarification_options?.length > 0 &&
                !inlineClarification &&
                !conceptCheck &&
                !completed && (
                  <div
                    className="suggested-responses"
                    aria-label="Clarify what you mean"
                  >
                    {socratic.clarification_options.map((option, index) => (
                      <button
                        key={index}
                        className="suggestion-chip"
                        disabled={busy}
                        onClick={() => sendMessage(option.label, index)}
                      >
                        {option.label}
                      </button>
                    ))}
                  </div>
                )}
              {assignment.tool === "socratic" && conceptCheck && !completed && (
                <div>
                  <ConceptCheck
                    check={conceptCheck}
                    selectedOption={selectedConceptOption}
                    busy={busy}
                    hintVisible={conceptCheckHintVisible}
                    onShowHint={() =>
                      setConceptCheckHintVisible((visible) => !visible)
                    }
                    onSelect={submitConceptCheck}
                  />
                </div>
              )}
              {assignment.tool === "socratic" && socratic.concept_check_response && !conceptCheck && (
                <div className="concept-check concept-check-feedback" role="status">
                  <strong>{socratic.concept_check_response.correct ? "Correct—this example applies the concept." : "Not quite—review the best example below."}</strong>
                  {!socratic.concept_check_response.correct && (
                    <p>{socratic.concept_check_response.correct_option?.text}</p>
                  )}
                  <p>Continue the discussion when you are ready.</p>
                </div>
              )}
              {assignment.tool === "socratic" && (
                <SocraticLearningSummary
                  assignmentId={assignment.id}
                  assignmentTitle={assignment.title}
                  studentName={studentName}
                  completed={completed}
                  submission={completed || submitReady ? {
                    reviewing: !completed,
                    startedAt: attempt.created_at,
                    completedAt: attempt.completed_at,
                    reflection: socratic.student_reflection || attempt.result?.student_reflection || socratic.completion_summary?.student_reflection,
                  } : null}
                  summary={socratic.completion_summary ?? (completed ? attempt.result?.completion_summary : null)}
                  messages={attempt.messages}
                  steps={assignment.student_config?.learning_steps || []}
                  stepBoundaries={stepBoundaries}
                  metrics={socratic.step_metrics || {}}
                  onUpdateFeedback={updateStepFeedback}
                  busy={busy}
                  onViewOriginal={viewOriginalSource}
                  canViewOriginal={canViewOriginal}
                />
              )}
              {!completed &&
                assignment.tool === "socratic" &&
                !assignment.student_config?.learning_steps?.length &&
                socratic.phase === "teaching" &&
                !showLearningSummary &&
                !conceptCheck &&
                !inlineClarification &&
                attempt.messages.some((item) => item.role === "user" && !item.tutoring_guardrail) && (
                  <button
                    type="button"
                    className="secondary compact"
                    disabled={busy}
                    onClick={() => setShowLearningSummary(true)}
                  >
                    Finish conversation and summarize
                  </button>
                )}
              {completed ? (
                <Result result={attempt.result || {}} />
              ) : assignment.tool === "socratic" &&
                (socratic.phase === "awaiting_reflection" ||
                  (socratic.phase === "teaching" && showLearningSummary)) ? (
                <form
                  ref={summaryFormRef}
                  className={`composer learning-reflection-form${finalLearningStepFinished ? " is-highlighted" : ""}`}
                  onSubmit={finishLearningSummary}
                >
                  {finalLearningStepFinished && <p className="summary-focus-label">Final step complete · Summarize your learning</p>}
                  <label htmlFor="student-learning-summary">
                    Summarize what you learned in your own words
                  </label>
                  <p className="help">
                    Explain the original question using the example from your
                    conversation.
                  </p>
                  <textarea
                    id="student-learning-summary"
                    ref={summaryInputRef}
                    value={studentReflection}
                    maxLength={4000}
                    rows={5}
                    disabled={busy}
                    onChange={(event) =>
                      setStudentReflection(event.target.value)
                    }
                  />
                  <button disabled={busy || !studentReflection.trim()}>
                    Get final feedback
                  </button>
                  {socratic.phase === "teaching" && !finalLearningStepFinished && (
                    <button
                      type="button"
                      className="secondary compact"
                      disabled={busy}
                      onClick={() => setShowLearningSummary(false)}
                    >
                      Keep chatting
                    </button>
                  )}
                </form>
              ) : assignment.tool === "socratic" &&
                socratic.phase === "ready_to_submit" ? (
                <p className="notice socratic-submission-notice">
                  Review your learning summary, then select Submit assignment.
                </p>
              ) : assignment.tool === "debate" && debate.phase === "awaiting_reflection" ? (
                <form className="composer learning-reflection-form" onSubmit={finishLearningSummary}>
                  <label htmlFor="student-debate-reflection">Write your final reflection</label>
                  <p className="help">Explain what changed or became more nuanced in your thinking. Your response will be shared with your instructor.</p>
                  <textarea id="student-debate-reflection" ref={summaryInputRef}
                    value={studentReflection} minLength={1} maxLength={4000} rows={5}
                    disabled={busy} onChange={(event)=>setStudentReflection(event.target.value)}/>
                  <button disabled={busy || !studentReflection.trim()}>Save final reflection</button>
                </form>
              ) : assignment.tool === "debate" && debate.phase === "ready_to_submit" ? (
                <p className="notice">Your reflection is saved. Review your work, then select Submit assignment.</p>
              ) : conceptCheck || inlineClarification ? null : (
                <form className="composer" onSubmit={send}>
                  <label className="sr-only" htmlFor="reply">
                    Your {milestone ? "reflection" : "message"}
                  </label>
                  <textarea
                    id="reply"
                    ref={inputRef}
                    value={message}
                    onChange={(e) => {
                      setMessage(e.target.value);
                      setIntentConfirmation("");
                    }}
                    disabled={busy || Boolean(preview)}
                    rows={milestone ? 7 : 3}
                    maxLength={20000}
                    placeholder={
                      milestone
                        ? "Write your reflection…"
                        : "Share your thinking…"
                    }
                    onKeyDown={(e) => {
                      if (
                        e.key === "Enter" &&
                        !e.shiftKey &&
                        !e.nativeEvent.isComposing
                      ) {
                        e.preventDefault();
                        send(e);
                      }
                    }}
                  />
                  {intentConfirmation ? (
                    <section className="intent-confirmation" aria-label="Confirm message intent">
                      <div role="status">
                        <strong className="intent-confirmation-question">{intentConfirmation}</strong>
                        <p>You can point to a specific question or send your draft as written.</p>
                      </div>
                      <div className="intent-confirmation-options">
                        <button type="button" className="secondary compact" onClick={() => {
                          setIntentConfirmation("");
                          inputRef.current?.focus();
                        }}>Edit message</button>
                        <button type="button" className="compact" onClick={confirmMessageIntent}>Send as written</button>
                      </div>
                    </section>
                  ) : (
                    <div>
                      <span className="help">
                        {milestone
                          ? "Submitting completes this assignment."
                          : "Enter to send · Shift + Enter for a new line"}
                      </span>
                      <button disabled={busy || Boolean(preview) || !message.trim()}>
                        {milestone ? "Submit reflection" : "Send message"}
                      </button>
                    </div>
                  )}
                </form>
              )}
            </>
          )}
        </section>
      </div>
      <EvidenceDrawer
        assignmentId={preview ? null : id}
        evidence={selectedEvidence}
        width={evidenceWidth}
        onClose={() => setSelectedEvidence(null)}
        onResizeStart={startEvidenceResize}
        onResize={resizeEvidence}
        onResizeEnd={stopEvidenceResize}
        onResizeKeyDown={resizeEvidenceWithKeyboard}
      />
      {finalFeedbackBusy && <GenerationStatus
        message="Evaluating your learning summary and preparing final feedback…"
        elapsedSeconds={generationSeconds}
        ariaLabel="LearningLab is preparing final feedback"
        fullScreen
      />}
      {assignment.tool === "socratic" && socraticGuideOpen && (
        <SocraticSpotlightTour
          step={Math.min(socraticTourStep, socraticTourSteps.length - 1)}
          steps={socraticTourSteps}
          onStep={setSocraticTourStep}
          onClose={closeSocraticGuide}
        />
      )}
    </>
  );
}
