import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import AutomaticRelations from "./AutomaticRelations";

const { get } = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock("../api/client", () => ({ default: { get } }));
beforeEach(() => get.mockReset());

const wiki = [{ id: "wiki-related", title: "人脸比对失败排查", score: 85, matched_terms: ["驾驶证", "人脸比对"] }];

it("displays knowledge and both issue types with matching reasons and links", async () => {
  get.mockResolvedValue({ data: { wiki, issues: [
    { id: "bug-related", title: "驾驶证业务受理失败", issue_type: "bug", status: "open", score: 76, matched_terms: ["驾驶证"] },
    { id: "feature-related", title: "增加人脸认证重试", issue_type: "feature", status: "accepted", score: 62, matched_terms: ["人脸比对"] },
  ] } });
  render(<MemoryRouter><AutomaticRelations source="wiki" sourceId="page" /></MemoryRouter>);
  expect(screen.getByRole("status")).toHaveTextContent("正在查找相似内容");
  expect(await screen.findByRole("link", { name: /人脸比对失败排查/ })).toHaveAttribute("href", "/wiki/wiki-related");
  expect(screen.getByRole("link", { name: /驾驶证业务受理失败/ })).toHaveAttribute("href", "/issues/bug-related");
  expect(screen.getByRole("link", { name: /增加人脸认证重试/ })).toHaveAttribute("href", "/issues/feature-related");
  expect(screen.getByText("驾驶证 · 人脸比对")).toBeInTheDocument();
  expect(screen.getByText("匹配度 85%")).toBeInTheDocument();
});

it("shows empty states and retries a failed load", async () => {
  get.mockRejectedValueOnce(new Error("network error")).mockResolvedValueOnce({ data: { wiki: [], issues: [] } });
  render(<MemoryRouter><AutomaticRelations source="wiki" sourceId="page" /></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: "重试" }));
  expect(await screen.findByText("暂无匹配的知识")).toBeInTheDocument();
  expect(screen.getByText("暂无匹配的问题或需求")).toBeInTheDocument();
  expect(get).toHaveBeenCalledTimes(2);
});

it("hides automatically related content at or below 50 percent", async () => {
  get.mockResolvedValue({ data: { wiki: [
    wiki[0],
    { id: "exactly-50", title: "50 percent match", score: 50, matched_terms: ["one"] },
    { id: "below-50", title: "Weak match", score: 49, matched_terms: ["one"] },
  ], issues: [
    { id: "strong-issue", title: "Strong issue", issue_type: "bug", status: "open", score: 51, matched_terms: ["one"] },
    { id: "weak-issue", title: "Weak issue", issue_type: "bug", status: "open", score: 50, matched_terms: ["one"] },
  ] } });
  render(<MemoryRouter><AutomaticRelations source="wiki" sourceId="page" /></MemoryRouter>);
  expect(await screen.findByRole("link", { name: /人脸比对失败排查/ })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /Strong issue/ })).toBeInTheDocument();
  expect(screen.queryByText("50 percent match")).not.toBeInTheDocument();
  expect(screen.queryByText("Weak match")).not.toBeInTheDocument();
  expect(screen.queryByText("Weak issue")).not.toBeInTheDocument();
});

it("discards an old page response when navigating and refreshes after an edit", async () => {
  let resolveOld!: (value: unknown) => void;
  get.mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve; }))
    .mockResolvedValue({ data: { wiki } });
  const { rerender } = render(<MemoryRouter><AutomaticRelations source="wiki" sourceId="old" revision="v1" /></MemoryRouter>);
  rerender(<MemoryRouter><AutomaticRelations source="issues" sourceId="new" revision="v1" /></MemoryRouter>);
  await screen.findByRole("link", { name: /人脸比对失败排查/ });
  await act(async () => resolveOld({ data: { wiki: [{ ...wiki[0], title: "Outdated result" }] } }));
  expect(screen.queryByText("Outdated result")).not.toBeInTheDocument();
  expect(screen.queryByText("相关问题 / 需求")).not.toBeInTheDocument();
  rerender(<MemoryRouter><AutomaticRelations source="issues" sourceId="new" revision="v2" /></MemoryRouter>);
  await waitFor(() => expect(get).toHaveBeenCalledTimes(3));
  expect(get).toHaveBeenLastCalledWith("/issues/new/recommendations");
});
