import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import PipelineLogs from "./PipelineLogs";
import { api } from "./api";
vi.mock("./api", () => ({ api: vi.fn() }));
const choices = [
  {
    id: "a",
    title: "Sprint planning",
    tool: "socratic",
    status: "published",
    can_manage: true,
  },
  {
    id: "other",
    title: "Another instructor’s assignment",
    tool: "socratic",
    status: "published",
    can_manage: false,
  },
  {
    id: "draft",
    title: "Unpublished activity",
    tool: "socratic",
    status: "draft",
    can_manage: true,
  },
];
const trace = (extra = {}) => ({
  id: "trace-one",
  trace_id: "trace-one",
  assignment_id: "a",
  assignment_title: "Sprint planning",
  course_title: "Software engineering",
  step_index: 0,
  started_at: "2026-12-10T15:30:00Z",
  elapsed_ms: 1750,
  duration_ms: 1750,
  status: "complete",
  diagnostic: false,
  source: "conversation",
  events: [
    {
      name: "message_classification_completed",
      elapsed_ms: 250,
      fields: { sources: 2 },
    },
  ],
  model_requests: [],
  decisions: [],
  reply: "What would you try first?",
  error: null,
  ...extra,
});
function mockApi({
  traces = [trace()],
  testTrace = trace({
    id: "test-one",
    trace_id: "test-one",
    diagnostic: true,
    source: "test",
  }),
} = {}) {
  api.mockImplementation(async (url) => {
    if (url === "/platform/assignments") return choices;
    if (url === "/platform/pipeline-logs?limit=100")
      return { traces: typeof traces === "function" ? traces() : traces };
    if (url === "/platform/pipeline-logs/test") return testTrace;
    throw new Error(`Unexpected API call: ${url}`);
  });
}
beforeEach(() => vi.clearAllMocks());
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

test("separates applied decisions, prompts, raw outputs, and parsed model JSON", async () => {
  mockApi({
    traces: [
      trace({
        decisions: [
          {
            name: "classification",
            data: { conversation_action: "give_support" },
          },
        ],
        model_requests: [
          {
            id: "call-1",
            stage: "course_message_classification",
            model: "gpt-6-luna",
            duration_ms: 250,
            instructions: [
              {
                role: "system",
                text: "Choose an action from the learner’s request.",
              },
            ],
            messages: [{ role: "user", content: "I do not know." }],
            output: '{"conversation_action":"continue"}',
            parsed_output: { conversation_action: "continue" },
          },
        ],
      }),
    ],
  });
  render(<PipelineLogs />);
  expect(
    await screen.findByRole("region", { name: "Request details" }),
  ).toBeInTheDocument();
  expect(
    screen.getByText(/restarting the server clears them/),
  ).toBeInTheDocument();
  const decisions = screen.getByRole("region", {
    name: "Applied pipeline decisions",
  });
  expect(
    within(decisions).getByText(/"conversation_action": "give_support"/),
  ).toBeInTheDocument();
  expect(
    within(decisions).queryByText(/"conversation_action": "continue"/),
  ).toBeNull();
  const calls = screen.getByRole("region", { name: "Chat model calls" });
  const user = userEvent.setup();
  await user.click(within(calls).getByText("Message classification"));
  expect(
    within(calls).getByText("Choose an action from the learner’s request."),
  ).toBeVisible();
  expect(
    within(calls).getByText(/"conversation_action": "continue"/),
  ).toBeVisible();
  await user.click(within(calls).getByText("Raw model response"));
  expect(
    within(calls).getByText('{"conversation_action":"continue"}'),
  ).toBeVisible();
  await user.click(within(calls).getByText("Input messages (1)"));
  expect(within(calls).getByText("I do not know.")).toBeVisible();
  expect(api.mock.calls.some(([, options]) => options?.method === "POST")).toBe(
    false,
  );
});

test("selects requests and filters by assignment, model, event, and attention", async () => {
  const second = trace({
    id: "trace-two",
    trace_id: "trace-two",
    assignment_id: "b",
    assignment_title: "Scrum values",
    status: "attention",
    reply: "A model service issue occurred.",
    events: [
      {
        name: "generation_failed",
        elapsed_ms: 50,
        fields: { error_type: "RateLimitError" },
      },
    ],
    model_requests: [
      {
        id: "other-call",
        stage: "socratic_turn",
        model: "model-two",
        error: { type: "RateLimitError", status_code: 429 },
      },
    ],
  });
  mockApi({ traces: [trace(), second] });
  render(<PipelineLogs />);
  const history = await screen.findByRole("complementary", {
    name: "Recent requests",
  });
  const user = userEvent.setup();
  await user.click(
    within(history).getByRole("button", { name: /Scrum values/ }),
  );
  expect(
    screen.getByText("A model service issue occurred."),
  ).toBeInTheDocument();
  expect(screen.queryByText("What would you try first?")).toBeNull();
  const filter = screen.getByRole("combobox", { name: "Assignment" });
  await user.selectOptions(filter, "a");
  expect(within(history).getAllByRole("button")).toHaveLength(1);
  expect(screen.getByText("What would you try first?")).toBeInTheDocument();
  await user.selectOptions(filter, "");
  const search = screen.getByRole("searchbox", { name: "Search logs" });
  await user.type(search, "model-two");
  expect(within(history).getAllByRole("button")).toHaveLength(1);
  expect(
    screen.getByText("A model service issue occurred."),
  ).toBeInTheDocument();
  await user.clear(search);
  await user.type(search, "generation_failed");
  expect(within(history).getAllByRole("button")).toHaveLength(1);
  await user.clear(search);
  await user.click(
    screen.getByRole("checkbox", { name: "Needs attention only" }),
  );
  expect(within(history).getAllByRole("button")).toHaveLength(1);
  await user.type(search, "no-such-request");
  expect(
    screen.getByRole("heading", { name: "No matching requests" }),
  ).toBeInTheDocument();
});

test("polls every five seconds, preserves selection, and stops when disabled or unmounted", async () => {
  vi.useFakeTimers();
  let traces = [
    trace(),
    trace({
      id: "trace-two",
      trace_id: "trace-two",
      assignment_title: "Second request",
      reply: "Selected reply",
    }),
  ];
  mockApi({ traces: () => traces });
  const view = render(<PipelineLogs />);
  await act(async () => {
    await Promise.resolve();
  });
  fireEvent.click(
    within(
      screen.getByRole("complementary", { name: "Recent requests" }),
    ).getByRole("button", { name: /Second request/ }),
  );
  traces = [
    trace({ id: "trace-new", trace_id: "trace-new", reply: "Newest reply" }),
    ...traces,
  ];
  await act(async () => {
    await vi.advanceTimersByTimeAsync(5000);
  });
  expect(screen.getByText("Selected reply")).toBeInTheDocument();
  expect(
    api.mock.calls.filter(([url]) => url.includes("?limit=100")),
  ).toHaveLength(2);
  fireEvent.click(
    screen.getByRole("checkbox", { name: "Refresh every 5 seconds" }),
  );
  await act(async () => {
    await vi.advanceTimersByTimeAsync(10000);
  });
  expect(
    api.mock.calls.filter(([url]) => url.includes("?limit=100")),
  ).toHaveLength(2);
  fireEvent.click(screen.getByRole("button", { name: "Refresh logs" }));
  await act(async () => {
    await Promise.resolve();
  });
  expect(
    api.mock.calls.filter(([url]) => url.includes("?limit=100")),
  ).toHaveLength(3);
  fireEvent.click(
    screen.getByRole("checkbox", { name: "Refresh every 5 seconds" }),
  );
  view.unmount();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(10000);
  });
  expect(
    api.mock.calls.filter(([url]) => url.includes("?limit=100")),
  ).toHaveLength(3);
});

test("runs a test with empty history and selects the returned trace immediately", async () => {
  mockApi({
    traces: [],
    testTrace: trace({
      id: "test-one",
      trace_id: "test-one",
      diagnostic: true,
      source: "test",
      reply: "Isolated test reply",
    }),
  });
  render(<PipelineLogs />);
  expect(
    await screen.findByRole("heading", {
      name: "Ready for your first conversation",
    }),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("option", { name: "Another instructor’s assignment" }),
  ).toBeNull();
  expect(
    screen.queryByRole("option", { name: "Unpublished activity" }),
  ).toBeNull();
  await userEvent
    .setup()
    .click(screen.getByRole("button", { name: "Run test" }));
  expect(api).toHaveBeenCalledWith("/platform/pipeline-logs/test", {
    method: "POST",
    body: { assignment_id: "a" },
  });
  expect(await screen.findByText("Isolated test reply")).toBeInTheDocument();
  expect(
    screen.getByText("Isolated instructor test. No student work was saved."),
  ).toBeInTheDocument();
  expect(
    within(
      screen.getByRole("complementary", { name: "Recent requests" }),
    ).getByRole("button"),
  ).toHaveAttribute("aria-pressed", "true");
});

test("keeps prior history when refresh or isolated test fails", async () => {
  let refreshFails = false;
  mockApi();
  const previous = api.getMockImplementation();
  api.mockImplementation((url, options) => {
    if (url.includes("?limit=100") && refreshFails)
      return Promise.reject(new Error("Logs unavailable."));
    if (url === "/platform/pipeline-logs/test")
      return Promise.reject(new Error("Test unavailable."));
    return previous(url, options);
  });
  render(<PipelineLogs />);
  expect(
    await screen.findByText("What would you try first?"),
  ).toBeInTheDocument();
  const user = userEvent.setup();
  refreshFails = true;
  await user.click(screen.getByRole("button", { name: "Refresh logs" }));
  expect(await screen.findByText("Logs unavailable.")).toBeInTheDocument();
  expect(
    screen.getByText("Showing the last available logs."),
  ).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Run test" }));
  expect(await screen.findByText("Test unavailable.")).toBeInTheDocument();
  expect(screen.getByText("What would you try first?")).toBeInTheDocument();
});

test("copies the selected trace and reports clipboard failures", async () => {
  mockApi();
  const user = userEvent.setup();
  const clipboard = vi
    .spyOn(navigator.clipboard, "writeText")
    .mockResolvedValue();
  render(<PipelineLogs />);
  const copy = await screen.findByRole("button", { name: "Copy log" });
  await user.click(copy);
  expect(clipboard).toHaveBeenCalledWith(JSON.stringify(trace(), null, 2));
  expect(screen.getByText("Log copied.")).toBeInTheDocument();
  clipboard.mockRejectedValueOnce(new Error("Clipboard blocked"));
  await user.click(copy);
  expect(
    await screen.findByText("Could not copy the log. Please try again."),
  ).toBeInTheDocument();
});

test("keeps history visible if test choices fail and displays failed model calls honestly", async () => {
  mockApi({
    traces: [
      trace({
        status: "attention",
        model_requests: [
          {
            id: "bad-call",
            model: "gpt-6-luna",
            stage: "socratic_turn",
            error: { type: "RateLimitError", status_code: 429 },
            duration_ms: 50,
          },
        ],
      }),
    ],
  });
  const previous = api.getMockImplementation();
  api.mockImplementation((url, options) =>
    url === "/platform/assignments"
      ? Promise.reject(new Error("Assignments unavailable."))
      : previous(url, options),
  );
  render(<PipelineLogs />);
  expect(
    await screen.findByText("What would you try first?"),
  ).toBeInTheDocument();
  expect(screen.getByText("Assignments unavailable.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Run test" })).toBeDisabled();
  await userEvent
    .setup()
    .click(
      within(
        screen.getByRole("region", { name: "Chat model calls" }),
      ).getByText("Guide response"),
    );
  expect(screen.getByText("RateLimitError · HTTP 429")).toBeVisible();
  expect(
    screen.getByText("No output was returned for this call."),
  ).toBeVisible();
  expect(
    screen.queryByText("Parsed model JSON · before backend validation"),
  ).toBeNull();
});

test("displays partial-history warnings without discarding visible requests", async () => {
  mockApi();
  const previous = api.getMockImplementation();
  api.mockImplementation((url, options) =>
    url.includes("?limit=100")
      ? Promise.resolve({
          traces: [trace()],
          warning:
            "The Socratic service is unavailable; showing local samples.",
        })
      : previous(url, options),
  );
  render(<PipelineLogs />);
  expect(
    await screen.findByText(
      "The Socratic service is unavailable; showing local samples.",
    ),
  ).toBeInTheDocument();
  expect(screen.getByText("What would you try first?")).toBeInTheDocument();
});

test("a stale refresh cannot overwrite a newly completed instructor test", async () => {
  let finishRefresh;
  mockApi();
  const previous = api.getMockImplementation();
  api.mockImplementation((url, options) =>
    url.includes("?limit=100")
      ? new Promise((resolve) => {
          finishRefresh = resolve;
        })
      : previous(url, options),
  );
  render(<PipelineLogs />);
  const user = userEvent.setup();
  await screen.findByRole("option", { name: "Sprint planning" });
  await user.click(screen.getByRole("button", { name: "Run test" }));
  await act(async () => {
    finishRefresh({ traces: [] });
  });
  expect(
    screen.getByRole("region", { name: "Request details" }),
  ).toBeInTheDocument();
  expect(
    screen.getByText("Isolated instructor test. No student work was saved."),
  ).toBeInTheDocument();
});


test("labels the unified answer and objective model stage clearly", async () => {
  mockApi({traces:[trace({model_requests:[{id:"eval",stage:"socratic_turn_evaluation",model:"gpt-6-luna",
    instructions:[{role:"system",text:"Assess the answer and task evidence."}],
    parsed_output:{feedback:{feedback:"Explain why the plan should change."},awards:[]},output:'{"awards":[]}'
  }]})]});
  render(<PipelineLogs />);
  const stage=await screen.findByText("Answer and objective evaluation");
  await userEvent.setup().click(stage);
  expect(screen.getByText("Assess the answer and task evidence.")).toBeVisible();
  expect(screen.getByText(/"awards": \[\]/)).toBeVisible();
});
