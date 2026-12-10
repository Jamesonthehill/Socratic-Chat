import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import PipelineLogs from "./PipelineLogs";
import { api } from "./api";

vi.mock("./api", () => ({ api: vi.fn() }));

test("runs a local test for a published Socratic assignment and shows its prompt", async () => {
  api.mockResolvedValueOnce([
    { id: "a", title: "Sprint planning", tool: "socratic", status: "published", can_manage: true },
    { id: "other", title: "Another instructor’s assignment", tool: "socratic", status: "published", can_manage: false },
  ]).mockResolvedValueOnce({
    assignment_title: "Sprint planning", elapsed_ms: 100, sample_message: "Can I have a hint?",
    events: [{ name: "llm_request_started", elapsed_ms: 30 }],
    model_requests: [{
      model: "gpt-6-luna", stage: "socratic_turn", reasoning_effort: "medium",
      instructions: [{ role: "system", text: "Ask one question." }],
    }],
    reply: "What would you try first?",
  });

  render(<PipelineLogs />);
  expect(await screen.findByRole("option", { name: "Sprint planning" })).toBeInTheDocument();
  expect(screen.queryByRole("option", { name: "Another instructor’s assignment" })).toBeNull();
  await userEvent.setup().click(screen.getByRole("button", { name: "Run test" }));
  expect(api).toHaveBeenCalledWith("/platform/pipeline-logs/test", { method: "POST", body: { assignment_id: "a" } });
  expect(await screen.findByText("gpt-6-luna")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Chat model calls" })).toBeInTheDocument();
  expect(screen.getByText("Ask one question.")).toBeInTheDocument();
});

test("clears the previous trace when a retry fails", async () => {
  api.mockResolvedValueOnce([
    { id: "a", title: "Sprint planning", tool: "socratic", status: "published", can_manage: true },
  ]).mockResolvedValueOnce({
    assignment_title: "Sprint planning", elapsed_ms: 100, sample_message: "Can I have a hint?",
    events: [], model_requests: [], reply: "What would you try first?",
  }).mockRejectedValueOnce(new Error("Test unavailable."));

  render(<PipelineLogs />);
  const user = userEvent.setup();
  const run = await screen.findByRole("button", { name: "Run test" });
  await user.click(run);
  expect(await screen.findByText("What would you try first?")).toBeInTheDocument();

  await user.click(run);
  expect(await screen.findByText("Test unavailable.")).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Pipeline test result" })).toBeNull();
});
