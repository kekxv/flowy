import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { describe, expect, it, vi } from "vitest"

import IssueDetailPage from "./IssueDetailPage"

const apiMocks = vi.hoisted(() => ({
  delete: vi.fn(),
  get: vi.fn(),
  patch: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
}))

vi.mock("../api/client", () => ({
  default: apiMocks,
}))

vi.mock("../api/connections", () => ({
  createExternalIssue: vi.fn(),
  linkExternalIssue: vi.fn(),
  listConnectionRepos: vi.fn(),
  listConnections: vi.fn().mockResolvedValue([]),
  listExternalLinks: vi.fn().mockResolvedValue([]),
  refreshExternalLink: vi.fn(),
  searchExternalIssues: vi.fn(),
  unlinkExternalIssue: vi.fn(),
}))

vi.mock("../store/authStore", () => ({
  useAuthStore: (selector: (state: { user: { id: string; role: string } }) => unknown) =>
    selector({ user: { id: "viewer", role: "member" } }),
}))

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, fallback?: string | object) => ({
      "comment_status.invalid": "无效",
      "comment_status.outdated": "已过时",
      "comment_status.duplicate": "重复",
      "comment_status.resolved": "已解决",
      "comment_status.valid": "有效",
    }[key] ?? (typeof fallback === "string" ? fallback : key)),
  }),
}))

describe("IssueDetailPage", () => {
  it("shows planned dates, estimate, and accumulated actual time on each issue detail", async () => {
    apiMocks.get.mockImplementation((url: string) => Promise.resolve({ data:
      url === "/issues/issue-0001" ? {
        id: "issue-0001", title: "Scheduled work", issue_type: "bug", status: "open",
        priority: "medium", created_at: "2026-10-15T00:00:00", description: "",
        reporter: { id: "other", display_name: "Reporter" }, assignees: [], labels: [], milestone_ids: [],
        start_date: "2026-10-20", due_date: "2026-10-25", time_estimate_ms: 7_200_000, actual_time_ms: 5_400_000,
      } : [],
    }))
    render(<MemoryRouter initialEntries={["/issues/issue-0001"]}>
      <Routes><Route path="/issues/:id" element={<IssueDetailPage />} /></Routes>
    </MemoryRouter>)
    const summary = await screen.findByRole("region", { name: "计划与工时" })
    expect(within(summary).getByText("2h")).toBeInTheDocument()
    expect(within(summary).getByText("1.5h")).toBeInTheDocument()
    expect(summary.textContent).toContain("10/20/2026")
    expect(summary.textContent).toContain("10/25/2026")
  })

  it.each(["bug", "feature"])("recommends knowledge in a %s detail page", async issueType => {
    apiMocks.get.mockImplementation((url: string) => Promise.resolve({ data:
      url === "/issues/issue-0001" ? {
        id: "issue-0001", title: "Authentication timeout", issue_type: issueType, status: "open",
        priority: "medium", created_at: "2026-10-15T00:00:00", description: "Token refresh expired",
        reporter: { id: "other", display_name: "Reporter" }, assignees: [], labels: [], milestone_ids: [],
      } : url === "/issues/issue-0001/recommendations" ? {
        wiki: [{ id: "auth-guide", title: "Authentication troubleshooting guide", score: 72, matched_terms: ["authentication", "token"] }],
      } : [],
    }))
    render(<MemoryRouter initialEntries={["/issues/issue-0001"]}>
      <Routes><Route path="/issues/:id" element={<IssueDetailPage />} /></Routes>
    </MemoryRouter>)
    expect(await screen.findByRole("link", { name: /Authentication troubleshooting guide/ })).toHaveAttribute("href", "/wiki/auth-guide")
    expect(apiMocks.get).toHaveBeenCalledWith("/issues/issue-0001/recommendations")
  })

  it.each([
    [[{ id: "viewer", role: "member" }], true],
    [[{ id: "other", role: "member" }], false],
    [[{ id: "viewer", role: "member" }, { id: "other", role: "member" }], false],
    [[{ id: "viewer", role: "member" }, { id: "other", role: "tester" }], false],
    [[{ id: "viewer", role: "member" }, { id: "viewer", role: "tester" }], false],
  ])("limits status editing to the sole member: %j", async (assignees, allowed) => {
    apiMocks.get.mockImplementation((url: string) => Promise.resolve({ data:
      url === "/issues/issue-0001" ? {
        id: "issue-0001", title: "Sole member", issue_type: "bug", status: "open",
        priority: "medium", created_at: "2026-10-15T00:00:00", description: "",
        reporter: { id: "other", display_name: "Reporter" }, assignees,
        labels: [], milestone_ids: [],
      } : [],
    }))
    render(<MemoryRouter initialEntries={["/issues/issue-0001"]}>
      <Routes><Route path="/issues/:id" element={<IssueDetailPage />} /></Routes>
    </MemoryRouter>)
    await screen.findByRole("heading", { name: "Sole member" })
    const statusButton = screen.queryByRole("button", { name: "issues.status.open" })
    if (allowed) {
      expect(statusButton).toBeInTheDocument()
      fireEvent.click(statusButton!)
      for (const status of ["open", "in_progress", "proposed", "accepted", "resolved", "closed", "cancelled", "rejected"]) {
        expect(screen.getAllByRole("button", { name: `issues.status.${status}` }).length).toBeGreaterThan(0)
      }
    } else {
      expect(statusButton).not.toBeInTheDocument()
    }
    expect(screen.queryByRole("link", { name: "common.edit" })).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "issues.priority.medium" })).not.toBeInTheDocument()
  })

  it("previews Markdown while composing a comment", async () => {
    apiMocks.get.mockImplementation((url: string) => {
      if (url === "/issues/issue-0001") {
        return Promise.resolve({
          data: {
            assignees: [],
            created_at: "2026-08-05T00:00:00",
            description: "已有描述",
            id: "issue-0001",
            issue_type: "bug",
            labels: [],
            milestone_ids: [],
            priority: "medium",
            reporter: { display_name: "Reporter" },
            status: "open",
            title: "评论预览",
          },
        })
      }
      if (url.endsWith("/comments") || url.endsWith("/assignee-logs")) {
        return Promise.resolve({ data: [] })
      }
      return Promise.resolve({ data: [] })
    })

    render(
      <MemoryRouter initialEntries={["/issues/issue-0001"]}>
        <Routes>
          <Route path="/issues/:id" element={<IssueDetailPage />} />
        </Routes>
      </MemoryRouter>,
    )

    // 描述与评论同页展示，无需切换 tab
    const comment = await screen.findByPlaceholderText("issues.write_comment")
    fireEvent.change(comment, { target: { value: "# 评论标题" } })
    fireEvent.click(screen.getByRole("button", { name: "Markdown 预览" }))

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "评论标题" })).toBeInTheDocument()
    })
  })

  it("shows and deletes Base62 attachments using their original labels", async () => {
    apiMocks.delete.mockReset()
    apiMocks.get.mockImplementation((url: string) => {
      if (url === "/issues/issue-0001") {
        return Promise.resolve({
          data: {
            assignees: [],
            created_at: "2026-08-05T00:00:00",
            description: "已有描述",
            id: "issue-0001",
            issue_type: "bug",
            labels: [],
            milestone_ids: [],
            priority: "medium",
            reporter: { display_name: "Reporter" },
            status: "open",
            title: "附件名称",
          },
        })
      }
      if (url.endsWith("/comments")) {
        return Promise.resolve({
          data: [
            {
              author: { id: "viewer", display_name: "Viewer" },
              body: "[项目 报告.txt](attachment:AbC123xyz)",
              created_at: "2026-08-05T00:00:00",
              id: "comment-1",
              replies: [],
              status: "valid",
            },
          ],
        })
      }
      return Promise.resolve({ data: [] })
    })
    vi.stubGlobal("confirm", vi.fn(() => true))

    render(
      <MemoryRouter initialEntries={["/issues/issue-0001"]}>
        <Routes>
          <Route path="/issues/:id" element={<IssueDetailPage />} />
        </Routes>
      </MemoryRouter>,
    )

    fireEvent.click(await screen.findByRole("tab", { name: /附件/ }))
    const filesTab = within(await screen.findByTestId("issue-files-tab"))
    // Rendered by the comment body and by the attachment chip.
    const attachmentLinks = filesTab.getAllByRole("link", { name: "项目 报告.txt" })
    expect(attachmentLinks).toHaveLength(2)
    expect(attachmentLinks[1]).toHaveAttribute(
      "href",
      "api/v1/bot-attachments/AbC123xyz",
    )

    fireEvent.click(filesTab.getByTitle("Delete"))
    await waitFor(() => {
      expect(apiMocks.delete).toHaveBeenCalledWith("/bot-attachments/AbC123xyz")
    })
    vi.unstubAllGlobals()
  })

  it("renders a non-valid comment status in the active locale", async () => {
    apiMocks.get.mockImplementation((url: string) => {
      if (url === "/issues/issue-0001") {
        return Promise.resolve({
          data: {
            assignees: [], created_at: "2026-08-05T00:00:00", description: "",
            id: "issue-0001", issue_type: "bug", labels: [], milestone_ids: [],
            priority: "medium", reporter: { display_name: "Reporter" }, status: "open", title: "状态翻译",
          },
        })
      }
      if (url.endsWith("/comments")) {
        return Promise.resolve({
          data: [{
            author: { id: "viewer", display_name: "Viewer" }, body: "已过时评论",
            created_at: "2026-08-05T00:00:00", id: "comment-1", replies: [], status: "outdated",
          }],
        })
      }
      return Promise.resolve({ data: [] })
    })

    render(
      <MemoryRouter initialEntries={["/issues/issue-0001"]}>
        <Routes><Route path="/issues/:id" element={<IssueDetailPage />} /></Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText("⚠ 已过时")).toBeInTheDocument()
  })
})
