import { render, screen, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { ImprovementConsentDialog } from "./StudentWorkspace";
vi.mock("./PdfMaterialPreview", () => ({ default: () => null }));
afterEach(cleanup);

test.each([
  ["Share this submission", "this_submission"],
  ["Share this and future assignments", "future_assignments"],
  ["Submit without sharing", "without_sharing"],
])("%s records the explicit choice", async (label, value) => {
  const choose = vi.fn();
  render(<ImprovementConsentDialog onChoose={choose} onClose={() => {}} busy={false} />);
  expect(screen.getByRole("dialog")).toHaveAccessibleName("Help us improve BrainTutor?");
  await userEvent.click(screen.getByRole("button", { name: label }));
  expect(choose).toHaveBeenCalledWith(value);
});

test("celebrates only a successful submission", () => {
  const { rerender } = render(<ImprovementConsentDialog busy onChoose={() => {}} onClose={() => {}} />);
  expect(screen.getByRole("status")).toHaveTextContent("Submitting your assignment");
  expect(screen.getByRole("button", { name: "Close sharing dialog" })).toBeDisabled();
  expect(screen.queryByText("Assignment submitted!")).not.toBeInTheDocument();
  rerender(<ImprovementConsentDialog complete onChoose={() => {}} onClose={() => {}} />);
  expect(screen.getByRole("status")).toHaveTextContent("Assignment submitted!");
  expect(screen.queryByRole("button", { name: "Share this submission" })).not.toBeInTheDocument();
});

test("can close the sharing dialog without choosing or submitting", async () => {
  const choose = vi.fn();
  render(<ImprovementConsentDialog onChoose={choose} onClose={() => {}} busy={false} />);
  expect(screen.getByRole("dialog")).toHaveTextContent("May our team use this chat, learning summary, and step difficulty ratings to improve the Socratic tutor?");
  expect(screen.queryByText(/affect your grade or access/i)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Close sharing dialog" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(choose).not.toHaveBeenCalled();
});
