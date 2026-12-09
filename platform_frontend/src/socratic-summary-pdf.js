import { jsPDF } from "jspdf";
import { STEP_DIFFICULTY_OPTIONS } from "./stepDifficulty.js";

const STANDARD_FONT_TEXT = /^[\u0020-\u007e\u00a0-\u00ff\u2013\u2014\u2018-\u201d\u2022\u2026]*$/u;
const COLORS = {
  ink: "#20243d", muted: "#53617a", edge: "#e1e5ef", navy: "#252345",
  purple: "#503a91", lavender: "#f1ebff", lilacBar: "#8b66cd",
  orange: "#843f16", peach: "#fff2e4", amberLine: "#e4a266",
  blue: "#314da3", blueTint: "#edf2ff", blueBar: "#576fca",
};

function withoutEmphasis(text) {
  return text?.replace(/\*\*([^*]+)\*\*|__([^_]+)__/g, (_, stars, underscores) => stars ?? underscores);
}

function canvasLines(text, context, width) {
  const lines = [];
  let line = "";
  for (const word of text.match(/\s+|\S+/gu) || []) {
    if (context.measureText(line + word).width <= width) {
      line += word;
      continue;
    }
    if (line.trim()) lines.push(line.trimEnd());
    line = "";
    for (const character of word.trimStart()) {
      if (line && context.measureText(line + character).width > width) {
        lines.push(line);
        line = "";
      }
      line += character;
    }
  }
  if (line.trim()) lines.push(line.trimEnd());
  return lines;
}

function formatStepTime(seconds) {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  const remaining = seconds % 60;
  return [hours && `${hours} hr`, minutes && `${minutes} min`, remaining && `${remaining} sec`]
    .filter(Boolean).join(" ") || "0 sec";
}

export function buildLearningSummaryPdf({
  assignmentTitle, studentName, submission, summary, correction, reviews, elapsed, turns, turnPoints, metrics,
}) {
  const pdf = new jsPDF({ unit: "pt", format: "letter", compress: true, putOnlyUsedFonts: true });
  const margin = 44;
  const pageWidth = pdf.internal.pageSize.getWidth();
  const pageHeight = pdf.internal.pageSize.getHeight();
  const textWidth = pageWidth - margin * 2;
  const pageBottom = pageHeight - 50;
  let y = margin;
  let canvas;

  pdf.setProperties({ title: `${assignmentTitle || "Socratic Chat"} - Learning summary`, creator: "LearningLab" });

  function font(size, bold, color) {
    pdf.setFont("helvetica", bold ? "bold" : "normal");
    pdf.setFontSize(size);
    pdf.setTextColor(color);
  }

  function roundBox(x, top, width, height, fill, radius = 10) {
    pdf.setFillColor(fill);
    pdf.roundedRect(x, top, width, height, radius, radius, "F");
  }

  function label(text, x, top, { size = 10, bold = false, color = COLORS.ink, align = "left" } = {}) {
    font(size, bold, color);
    pdf.text(String(text), x, top, { align, baseline: "top" });
  }

  function reserve(height) {
    if (y + height <= pageBottom) return;
    pdf.addPage();
    label("LearningLab", margin, margin - 6, { bold: true, color: COLORS.purple });
    label("Learning journey", pageWidth - margin, margin - 6, { color: COLORS.muted, align: "right" });
    pdf.setDrawColor(COLORS.edge);
    pdf.line(margin, margin + 11, pageWidth - margin, margin + 11);
    y = margin + 28;
  }

  function prepareCanvas(block) {
    canvas ||= document.createElement("canvas");
    const scale = 3;
    canvas.width = Math.ceil(block.width * scale);
    canvas.height = Math.ceil(block.leading * scale);
    const context = canvas.getContext("2d");
    if (!context) throw new Error("A text canvas could not be created.");
    context.font = `${block.bold ? 700 : 400} ${block.size * scale}px system-ui, sans-serif`;
    context.fillStyle = block.color;
    context.textBaseline = "top";
    return context;
  }

  function layout(text, { size = 11, bold = false, color = COLORS.ink, width = textWidth } = {}) {
    const block = { size, bold, color, width, leading: size * 1.45, lines: [] };
    if (!text?.trim()) return block;

    font(size, bold, color);
    for (const paragraph of text.trim().split(/\r?\n/)) {
      if (STANDARD_FONT_TEXT.test(paragraph)) {
        const lines = paragraph ? pdf.splitTextToSize(paragraph, width) : [""];
        block.lines.push(...lines.map(content => ({ content, useCanvas: false })));
      } else {
        const context = prepareCanvas(block);
        const lines = canvasLines(paragraph, context, canvas.width - 2);
        block.lines.push(...lines.map(content => ({ content, useCanvas: true })));
      }
    }
    return block;
  }

  function drawLine(block, line, x, top) {
    if (!line.content) return;
    if (line.useCanvas) {
      const context = prepareCanvas(block);
      context.fillText(line.content, 0, 0);
      pdf.addImage(canvas, "PNG", x, top, canvas.width / 3, canvas.height / 3);
    } else {
      label(line.content, x, top, block);
    }
  }

  function drawBlock(block, x, top) {
    block.lines.forEach((line, index) => drawLine(block, line, x, top + index * block.leading));
    return block.lines.length * block.leading;
  }

  function write(text, options = {}) {
    const block = layout(text, options);
    if (!block.lines.length) return;
    for (const line of block.lines) {
      reserve(block.leading);
      drawLine(block, line, margin, y);
      y += block.leading;
    }
    y += options.gap ?? 8;
  }

  function heading(text, keepWith = 26) {
    reserve(30 + keepWith);
    y += 3;
    write(text, { size: 15, bold: true, gap: 5 });
  }

  function callout(title, text, warm = false) {
    const pad = 11;
    const fill = warm ? COLORS.peach : COLORS.lavender;
    const color = warm ? COLORS.orange : COLORS.purple;
    const bar = warm ? COLORS.amberLine : COLORS.lilacBar;
    const block = layout(text, { size: 10.5, width: textWidth - 2 * pad - 4 });
    if (!block.lines.length) return;
    const chrome = 36;
    const compactHeight = chrome + block.lines.length * block.leading;
    reserve(compactHeight <= 170 ? compactHeight : chrome + 2 * block.leading);

    for (let index = 0; index < block.lines.length;) {
      reserve(chrome + block.leading);
      const fit = Math.floor((pageBottom - y - chrome) / block.leading);
      const lines = block.lines.slice(index, index + fit);
      const height = chrome + lines.length * block.leading;
      roundBox(margin, y, textWidth, height, fill, 8);
      roundBox(margin + 4, y + 7, 2, height - 14, bar, 1);
      label(index === 0 ? title : title + " (continued)", margin + pad + 4, y + 11, { bold: true, color });
      drawBlock({ ...block, lines }, margin + pad + 4, y + 24);
      index += lines.length;
      y += height + 10;
    }
  }

  function drawHeader() {
    const inset = 22;
    const width = textWidth - 2 * inset;
    const title = layout(assignmentTitle || "Socratic Chat", { size: 15, color: "#eae6ff", width });
    const completion = submission?.reviewing ? "Ready to submit" : submission ? "Submitted" : "";
    const meta = layout([studentName, completion].filter(Boolean).join("  |  "), { size: 10, color: "#eae6ff", width });
    const height = 96 + title.lines.length * title.leading + meta.lines.length * meta.leading;
    roundBox(margin, y, textWidth, height, COLORS.navy, 13);
    roundBox(margin + inset, y + 18, 20, 3, "#b79af2", 1.5);
    label("LearningLab  /  Socratic Chat", margin + inset + 28, y + 13, { size: 10, bold: true, color: "#eae6ff" });
    label("Learning journey", margin + inset, y + 36, { size: 31, bold: true, color: "#ffffff" });
    const titleHeight = drawBlock(title, margin + inset, y + 77);
    drawBlock(meta, margin + inset, y + 83 + titleHeight);
    y += height + 16;
  }

  function drawStats() {
    const stats = [];
    if (elapsed) stats.push({ title: "Elapsed time", value: elapsed, fill: COLORS.lavender, color: COLORS.purple });
    stats.push({ title: "Chat turns", value: String(turns), fill: COLORS.blueTint, color: COLORS.blue });
    const gap = 10;
    const width = (textWidth - gap * (stats.length - 1)) / stats.length;
    reserve(64);
    stats.forEach((stat, index) => {
      const x = margin + index * (width + gap);
      roundBox(x, y, width, 62, stat.fill);
      label(stat.title, x + 14, y + 11, { size: 10, bold: true, color: stat.color });
      label(stat.value, x + 14, y + 25, { size: 23, bold: true, color: COLORS.ink });
    });
    y += 70;
    if (elapsed) write("Elapsed time includes breaks.", { size: 9, color: COLORS.muted, gap: 9 });
  }

  const steps = reviews.map(review => {
    const name = `Step ${review.step_index + 1}`;
    const recorded = metrics[String(review.step_index)] || {};
    const seconds = Number.isFinite(recorded.elapsed_seconds) && recorded.elapsed_seconds >= 0
      ? recorded.elapsed_seconds : null;
    return {
      ...review, name, seconds,
      turns: turnPoints.find(point => point.label === name)?.value ?? null,
      difficulty: STEP_DIFFICULTY_OPTIONS.find(option => option.value === recorded.difficulty)?.label,
    };
  });

  function drawActivity() {
    const rows = steps.filter(step => step.seconds !== null || step.turns !== null);
    if (!rows.length) return;
    const columns = [
      { key: "seconds", title: "Elapsed time", color: COLORS.purple, bar: COLORS.lilacBar, fill: COLORS.lavender, format: formatStepTime },
      { key: "turns", title: "Chat turns", color: COLORS.blue, bar: COLORS.blueBar, fill: COLORS.blueTint, format: String },
    ].filter(({ key }) => rows.some(row => row[key] !== null));
    const panelHeight = 52 + 23 * rows.length;
    reserve(panelHeight);
    roundBox(margin, y, textWidth, panelHeight, "#f6f7fc");
    label("Activity by step", margin + 13, y + 11, { size: 12, bold: true });

    const columnWidth = (textWidth - 86) / columns.length;
    columns.forEach((column, index) => {
      const x = margin + 73 + index * columnWidth;
      const valueWidth = column.key === "seconds" ? 101 : 29;
      const trackWidth = columnWidth - valueWidth - 10;
      const highest = Math.max(1, ...rows.map(step => step[column.key] ?? 0));
      label(column.title, x, y + 31, { size: 9, bold: true, color: column.color });
      rows.forEach((step, rowIndex) => {
        const top = y + 50 + rowIndex * 23;
        const value = step[column.key];
        roundBox(x, top + 2, trackWidth, 6, column.fill, 3);
        if (value > 0) {
          const barWidth = trackWidth * value / highest;
          roundBox(x, top + 2, barWidth, 6, column.bar, Math.min(2, barWidth / 2));
        }
        label(value === null ? "-" : column.format(value), x + trackWidth + 8, top, { size: 9 });
      });
    });
    rows.forEach((step, index) => {
      label(step.name, margin + 13, y + 50 + index * 23, { size: 9, bold: true });
    });
    y += panelHeight + 13;
  }

  drawHeader();
  if (submission) {
    drawStats();
    drawActivity();
  }

  const comment = withoutEmphasis(summary?.final_comment);
  if (comment) {
    heading("Overall tutor feedback");
    const adjustment = withoutEmphasis(correction)?.trim();
    const index = adjustment ? comment.indexOf(adjustment) : -1;
    if (index >= 0) {
      write(comment.slice(0, index));
      callout("What to improve", adjustment, true);
      write(comment.slice(index + adjustment.length));
    } else {
      write(comment);
    }
  }
  if (summary?.next_action) callout("What to practice next", withoutEmphasis(summary.next_action), true);
  const reflection = summary?.student_reflection || submission?.reflection;
  if (reflection?.trim()) {
    heading("Student reflection");
    write(reflection);
  }

  if (steps.length) heading("Step-by-step feedback", 52);
  for (const step of steps) {
    const details = [
      step.seconds !== null && formatStepTime(step.seconds),
      step.turns !== null && `${step.turns} ${step.turns === 1 ? "turn" : "turns"}`,
      step.difficulty,
    ].filter(Boolean);
    reserve(54);
    pdf.setDrawColor(COLORS.edge);
    pdf.line(margin, y, pageWidth - margin, y);
    y += 8;
    write(step.title ? `${step.name} - ${step.title}` : step.name, { size: 12, bold: true, gap: 2 });
    if (details.length) write(details.join("  |  "), { size: 9, bold: true, color: COLORS.purple, gap: 7 });
    for (const [category, name] of [["understood", "What you understood"], ["clarified", "What became clearer"], ["revisit", "A helpful reminder"]]) {
      for (const finding of step[category] || []) {
        if (!finding.explanation?.trim()) continue;
        reserve(31);
        write(name, { size: 9.5, bold: true, color: category === "revisit" ? COLORS.orange : COLORS.muted, gap: 2 });
        write(withoutEmphasis(finding.explanation), { size: 10.5 });
      }
    }
    const evidence = step.source;
    if (evidence?.evidence_quote && evidence.text?.includes(evidence.evidence_quote)) {
      const reference = [evidence.title, evidence.page_number && `p. ${evidence.page_number}`].filter(Boolean).join(", ");
      callout(`${step.name} course evidence`, [evidence.evidence_quote, reference].filter(Boolean).join("\n"));
    }
    y += 5;
  }

  const reminders = summary?.concepts_to_revisit?.length
    ? summary.concepts_to_revisit.map(({ correction: reminder }) => reminder) : [summary?.misconception_correction].filter(Boolean);
  if (reminders.length) callout("Helpful reminders", reminders.map(withoutEmphasis).join("\n\n"), true);

  const pageCount = pdf.getNumberOfPages();
  for (let page = 1; page <= pageCount; page += 1) {
    pdf.setPage(page);
    pdf.setDrawColor(COLORS.edge);
    pdf.line(margin, pageHeight - 36, pageWidth - margin, pageHeight - 36);
    label("LearningLab learning summary", margin, pageHeight - 28, { size: 9, color: COLORS.muted });
    label(`${page} / ${pageCount}`, pageWidth - margin, pageHeight - 28, { size: 9, color: COLORS.muted, align: "right" });
  }
  return pdf;
}

export function downloadLearningSummaryPdf(report) {
  const filename = report.assignmentTitle?.trim().replace(/[^\p{L}\p{N}]+/gu, "-").slice(0, 90).replace(/^-+|-+$/g, "") || "learninglab";
  buildLearningSummaryPdf(report).save(`${filename}-learning-summary.pdf`);
}
