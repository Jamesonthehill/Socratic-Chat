import { useEffect, useRef, useState } from "react";

const PEAK_TURN_COLOR = {
  linearGradient: { x1: 0, y1: 0, x2: 0, y2: 1 },
  stops: [[0, "#6152da"], [1, "#3c49b6"]],
};

function formatElapsed(seconds) {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  const remainder = seconds % 60;
  return [hours && `${hours} hr`, minutes && `${minutes} min`, remainder && `${remainder} sec`]
    .filter(Boolean).join(" ") || "0 sec";
}

function formatDurationTick(seconds) {
  if (seconds >= 3600) return `${Math.round(seconds / 360) / 10} hr`;
  if (seconds >= 60) return `${Math.round(seconds / 6) / 10} min`;
  return `${seconds} sec`;
}

function chartComment(points, isDuration, highestValue) {
  if (!isDuration && highestValue === 0) return "You sent no messages to the tutor.";
  if (points.length === 1) {
    return isDuration
      ? "Elapsed time includes breaks."
      : "Each turn is one message you sent to the tutor.";
  }

  const leaders = points.filter(({ value }) => value === highestValue);
  if (leaders.length === points.length) {
    return isDuration
      ? "Recorded time was the same across the steps shown, including breaks."
      : "You sent the same number of messages in each step.";
  }

  const steps = new Intl.ListFormat("en").format(leaders.map(({ label }) => label));
  return isDuration
    ? `${steps} ${leaders.length === 1 ? "had" : "tied for"} the longest recorded time, including breaks.`
    : `You sent the most messages in ${steps}.`;
}

export default function SocraticSubmissionChart({ title, points, isDuration = false }) {
  const container = useRef(null);
  const chart = useRef(null);
  const [failed, setFailed] = useState(false);
  const highestValue = Math.max(...points.map(({ value }) => value));
  const highlightPeak = !isDuration && points.some(({ value }) => value < highestValue);

  useEffect(() => () => {
    chart.current?.destroy();
    chart.current = null;
  }, []);

  useEffect(() => {
    const categories = points.map(point => point.label);
    const data = points.map(({ value }) => isDuration ? value : {
      y: value,
      color: highlightPeak && value === highestValue ? PEAK_TURN_COLOR : "#8c9ae0",
    });
    if (chart.current) {
      chart.current.xAxis[0].setCategories(categories, false);
      chart.current.series[0].setData(data, true, false);
      return undefined;
    }

    let disposed = false;
    import("highcharts").then(({ default: Highcharts }) => {
      if (disposed || !container.current) return;
      chart.current = Highcharts.chart(container.current, {
        chart: {
          type: "column",
          animation: false,
          backgroundColor: "transparent",
          height: isDuration ? 176 : 200,
          style: { fontFamily: "inherit" },
        },
        title: { text: null },
        credits: { enabled: false },
        accessibility: { enabled: false },
        legend: { enabled: false },
        xAxis: {
          categories,
          lineColor: "#bac6da",
          labels: { style: { color: "#475875", fontWeight: isDuration ? "400" : "600" } },
        },
        yAxis: {
          title: { text: null },
          min: 0,
          softMax: 1,
          allowDecimals: false,
          gridLineColor: "#e0e7f0",
          gridLineDashStyle: isDuration ? "Solid" : "Dash",
          labels: {
            style: { color: "#475875" },
            ...(isDuration ? { formatter() { return formatDurationTick(this.value); } } : {}),
          },
        },
        tooltip: isDuration
          ? { pointFormatter() { return `<b>${formatElapsed(this.y)}</b>`; } }
          : { pointFormatter() { return `<b>${this.y}</b> ${this.y === 1 ? "turn" : "turns"}`; } },
        plotOptions: {
          series: {
            animation: false,
            dataLabels: {
              enabled: true,
              formatter() { return isDuration ? formatElapsed(this.y) : String(this.y); },
              style: { color: "#263956", textOutline: "none" },
            },
          },
          column: {
            borderWidth: 0,
            borderRadius: isDuration ? 4 : 7,
            maxPointWidth: isDuration ? 38 : 46,
          },
        },
        series: [{
          name: isDuration ? "Elapsed time" : "Messages",
          color: isDuration ? "#6c53b4" : "#3659b5",
          data,
        }],
      });
      setFailed(false);
    }).catch(error => {
      if (disposed) return;
      console.error("Could not render the submission chart.", error);
      setFailed(true);
    });
    return () => { disposed = true; };
  }, [points, isDuration, highlightPeak, highestValue]);

  const details = points.map(({ label, title: stepTitle, value }) => {
    const name = stepTitle ? `${label} (${stepTitle})` : label;
    const formatted = isDuration ? formatElapsed(value) : `${value} ${value === 1 ? "turn" : "turns"}`;
    return `${name}, ${formatted}`;
  });

  return <figure className={isDuration ? "learning-recap-chart" : "learning-recap-chart learning-recap-chart--turns"}>
    <figcaption>{title}</figcaption>
    <div ref={container} role="img" hidden={failed} aria-label={`${title}. ${details.join(". ")}`} />
    {isDuration ? (
      failed && <ul>{details.map((detail, index) => <li key={points[index].label}>{detail}</li>)}</ul>
    ) : (
      <ul className="learning-recap-turn-breakdown" aria-label="Chat turn breakdown">
        {points.map(({ label, title: stepTitle, value }) => (
          <li key={label} className={highlightPeak && value === highestValue ? "is-peak" : undefined}>
            <span className="learning-recap-turn-step">{label}</span>
            <span className="learning-recap-turn-count">
              <strong>{value}</strong> {value === 1 ? "turn" : "turns"}
            </span>
            {stepTitle && <span className="learning-recap-turn-title">{stepTitle}</span>}
          </li>
        ))}
      </ul>
    )}
    <p className="learning-recap-chart-comment">{chartComment(points, isDuration, highestValue)}</p>
  </figure>;
}
