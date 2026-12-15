import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import IssueEditPage from "./IssueEditPage";

const mocks = vi.hoisted(() => ({ getIssue: vi.fn(), updateIssue: vi.fn() }));
vi.mock("../api/issues", () => ({ getIssue: mocks.getIssue, updateIssue: mocks.updateIssue }));
vi.mock("../components/MarkdownEditor", () => ({ default: () => <textarea aria-label="描述" /> }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (_key: string, fallback?: string) => fallback ?? _key }) }));

beforeEach(() => {
  mocks.getIssue.mockResolvedValue({
    id: "issue-1", title: "Release", description: "", status: "open", priority: "medium",
    start_date: "2026-06-01", due_date: "2026-06-10", time_estimate_ms: 5_400_000,
  });
  mocks.updateIssue.mockResolvedValue({ id: "issue-1" });
});

it("loads the stored estimate as hours and saves the edited value as milliseconds", async () => {
  render(<MemoryRouter initialEntries={["/issues/issue-1/edit"]}><Routes><Route path="/issues/:id/edit" element={<IssueEditPage />} /></Routes></MemoryRouter>);
  const estimate = await screen.findByRole("spinbutton", { name: "预估工时（小时）" });
  expect(estimate).toHaveValue(1.5);
  fireEvent.change(estimate, { target: { value: "2.25" } });
  fireEvent.click(screen.getByRole("button", { name: "common.save" }));
  await waitFor(() => expect(mocks.updateIssue).toHaveBeenCalledWith("issue-1", expect.objectContaining({ time_estimate_ms: 8_100_000 })));
});
