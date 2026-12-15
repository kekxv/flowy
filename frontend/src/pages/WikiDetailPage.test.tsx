import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import WikiDetailPage from "./WikiDetailPage"

const wikiMocks = vi.hoisted(() => ({
  addCollaborator: vi.fn(),
  createWikiShareLink: vi.fn(),
  deleteWikiPage: vi.fn(),
  getWikiPage: vi.fn(),
  getWikiUploadLimit: vi.fn(),
  listCollaborators: vi.fn(),
  removeCollaborator: vi.fn(),
  updateWikiPage: vi.fn(),
  uploadWikiFile: vi.fn(),
}))

vi.mock("../api/wiki", () => wikiMocks)
const apiMocks = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock("../api/client", () => ({ default: apiMocks }))
beforeEach(() => { apiMocks.get.mockResolvedValue({ data: { wiki: [], issues: [] } }) })
vi.mock("../store/authStore", () => ({
  useAuthStore: (selector: (state: { user: { id: string; role: string } }) => unknown) =>
    selector({ user: { id: "admin-user", role: "admin" } }),
}))
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (_key: string, fallback?: string | object) => typeof fallback === "string" ? fallback : _key }),
}))

describe("WikiDetailPage", () => {
  it("shows edit controls to an admin for a page owned by another user", async () => {
    wikiMocks.getWikiPage.mockResolvedValue({
      collaborator_ids: [],
      content: "Private content",
      created_at: "2026-08-05T00:00:00",
      id: "private-page",
      is_public: false,
      owner_display_name: "Owner",
      owner_id: "owner-user",
      owner_name: "owner",
      slug: "private-page",
      tags: "",
      title: "Private page",
      updated_at: "2026-08-05T00:00:00",
      weight: 0,
    })
    wikiMocks.listCollaborators.mockResolvedValue([])
    wikiMocks.getWikiUploadLimit.mockResolvedValue({ limit: 5 * 1024 * 1024, limit_mb: 5 })

    render(
      <MemoryRouter initialEntries={["/wiki/private-page"]}>
        <Routes>
          <Route path="/wiki/:id" element={<WikiDetailPage />} />
        </Routes>
      </MemoryRouter>,
    )

    const editButton = await screen.findByRole("button", { name: "Edit" })
    fireEvent.click(editButton)
    expect(screen.getByRole("button", { name: "Save" })).toBeInTheDocument()
    expect(screen.getByRole("complementary", { name: "手机页面实时预览" })).toBeInTheDocument()
  })

  it("deletes a page owned by another user when an administrator confirms", async () => {
    vi.stubGlobal("confirm", vi.fn(() => true))
    wikiMocks.getWikiPage.mockResolvedValue({
      collaborator_ids: [],
      content: "Private content",
      created_at: "2026-08-05T00:00:00",
      id: "private-page",
      is_public: false,
      owner_display_name: "Owner",
      owner_id: "owner-user",
      owner_name: "owner",
      slug: "private-page",
      tags: "",
      title: "Private page",
      updated_at: "2026-08-05T00:00:00",
      weight: 0,
    })
    wikiMocks.listCollaborators.mockResolvedValue([])
    wikiMocks.getWikiUploadLimit.mockResolvedValue({ limit: 5 * 1024 * 1024, limit_mb: 5 })
    wikiMocks.deleteWikiPage.mockResolvedValue(undefined)

    render(
      <MemoryRouter initialEntries={["/wiki/private-page"]}>
        <Routes>
          <Route path="/wiki/:id" element={<WikiDetailPage />} />
          <Route path="/wiki" element={<p>Wiki list</p>} />
        </Routes>
      </MemoryRouter>,
    )

    fireEvent.click(await screen.findByRole("button", { name: "Delete page" }))
    await waitFor(() => expect(wikiMocks.deleteWikiPage).toHaveBeenCalledWith("private-page"))
    expect(await screen.findByText("Wiki list")).toBeInTheDocument()
  })

  it("does not limit file extensions in either Wiki upload picker", async () => {
    wikiMocks.getWikiPage.mockResolvedValue({
      collaborator_ids: [], content: "", created_at: "2026-08-05T00:00:00", id: "wiki-page",
      is_public: false, owner_display_name: "Owner", owner_id: "admin-user", owner_name: "owner",
      slug: "wiki-page", tags: "", title: "Wiki page", updated_at: "2026-08-05T00:00:00", weight: 0,
    })
    wikiMocks.listCollaborators.mockResolvedValue([])
    wikiMocks.getWikiUploadLimit.mockResolvedValue({ limit: 5 * 1024 * 1024, limit_mb: 5 })

    render(
      <MemoryRouter initialEntries={["/wiki/wiki-page"]}>
        <Routes><Route path="/wiki/:id" element={<WikiDetailPage />} /></Routes>
      </MemoryRouter>,
    )

    fireEvent.click(await screen.findByRole("button", { name: "Edit" }))
    for (const picker of document.querySelectorAll<HTMLInputElement>('input[type="file"]')) {
      expect(picker).not.toHaveAttribute("accept")
    }
  })

  it("provides a Markdown summary input while editing", async () => {
    wikiMocks.getWikiPage.mockResolvedValue({
      collaborator_ids: [], content: "", created_at: "2026-08-05T00:00:00", id: "wiki-page",
      is_public: false, owner_display_name: "Owner", owner_id: "admin-user", owner_name: "owner",
      slug: "wiki-page", summary: "**Existing** summary", tags: "", title: "Wiki page", updated_at: "2026-08-05T00:00:00", weight: 0,
    })
    wikiMocks.listCollaborators.mockResolvedValue([])
    wikiMocks.getWikiUploadLimit.mockResolvedValue({ limit: 5 * 1024 * 1024, limit_mb: 5 })

    render(<MemoryRouter initialEntries={["/wiki/wiki-page"]}><Routes><Route path="/wiki/:id" element={<WikiDetailPage />} /></Routes></MemoryRouter>)

    fireEvent.click(await screen.findByRole("button", { name: "Edit" }))
    expect(screen.getByLabelText("Summary (Markdown)")).toHaveValue("**Existing** summary")
  })

  it("creates a temporary read-only share link from the page toolbar", async () => {
    wikiMocks.getWikiPage.mockResolvedValue({
      collaborator_ids: [], content: "## Section\n\nBody", created_at: "2026-08-05T00:00:00", id: "wiki-page",
      is_public: false, owner_display_name: "Owner", owner_id: "admin-user", owner_name: "owner",
      slug: "wiki-page", summary: "", tags: "", title: "Wiki page", updated_at: "2026-08-05T00:00:00", weight: 0,
    })
    wikiMocks.listCollaborators.mockResolvedValue([])
    wikiMocks.getWikiUploadLimit.mockResolvedValue({ limit: 5 * 1024 * 1024, limit_mb: 5 })
    wikiMocks.createWikiShareLink.mockResolvedValue({
      url: "https://flowy.example/#/public/bot-details/share-token",
      expires_at: "2099-01-01T00:00:00Z",
      expires_in_minutes: 1440,
    })

    render(<MemoryRouter initialEntries={["/wiki/wiki-page"]}><Routes><Route path="/wiki/:id" element={<WikiDetailPage />} /></Routes></MemoryRouter>)

    fireEvent.click(await screen.findByRole("button", { name: "生成共享链接" }))

    await waitFor(() => expect(wikiMocks.createWikiShareLink).toHaveBeenCalledWith("wiki-page"))
    expect(await screen.findByRole("dialog")).toBeInTheDocument()
    expect(screen.getByDisplayValue("https://flowy.example/#/public/bot-details/share-token")).toBeInTheDocument()
  })

  it("shows automatically recommended related wiki pages and issues", async () => {
    wikiMocks.getWikiPage.mockResolvedValue({
      collaborator_ids: [], content: "## Authentication", created_at: "2026-08-05T00:00:00", id: "wiki-page",
      is_public: true, owner_display_name: "Owner", owner_id: "admin-user", owner_name: "owner",
      slug: "wiki-page", summary: "", tags: "", title: "Authentication guide", updated_at: "2026-08-05T00:00:00", weight: 0,
    })
    wikiMocks.listCollaborators.mockResolvedValue([])
    apiMocks.get.mockResolvedValue({ data: {
      wiki: [{ id: "wiki-related", title: "Token refresh guide", score: 58, matched_terms: ["token"] }],
      issues: [{ id: "issue-related", title: "Token refresh fails", issue_type: "bug", status: "open", score: 42, matched_terms: ["token"] }],
    } })
    wikiMocks.getWikiUploadLimit.mockResolvedValue({ limit: 5 * 1024 * 1024, limit_mb: 5 })

    render(<MemoryRouter initialEntries={["/wiki/wiki-page"]}><Routes><Route path="/wiki/:id" element={<WikiDetailPage />} /></Routes></MemoryRouter>)

    expect(await screen.findByRole("link", { name: /Token refresh guide/ })).toHaveAttribute("href", "/wiki/wiki-related")
    expect(screen.getByRole("link", { name: /Token refresh fails/ })).toHaveAttribute("href", "/issues/issue-related")
  })

  it("deletes an owner page after confirmation and returns to the wiki list", async () => {
    vi.stubGlobal("confirm", vi.fn(() => true))
    wikiMocks.getWikiPage.mockResolvedValue({
      collaborator_ids: [], content: "", created_at: "2026-08-05T00:00:00", id: "wiki-page",
      is_public: false, owner_display_name: "Owner", owner_id: "admin-user", owner_name: "owner",
      slug: "wiki-page", summary: "", tags: "", title: "Wiki page", updated_at: "2026-08-05T00:00:00", weight: 0,
    })
    wikiMocks.listCollaborators.mockResolvedValue([])
    wikiMocks.getWikiUploadLimit.mockResolvedValue({ limit: 5 * 1024 * 1024, limit_mb: 5 })
    wikiMocks.deleteWikiPage.mockResolvedValue(undefined)

    render(
      <MemoryRouter initialEntries={["/wiki/wiki-page"]}>
        <Routes>
          <Route path="/wiki/:id" element={<WikiDetailPage />} />
          <Route path="/wiki" element={<p>Wiki list</p>} />
        </Routes>
      </MemoryRouter>,
    )

    fireEvent.click(await screen.findByRole("button", { name: "Delete page" }))

    await waitFor(() => expect(wikiMocks.deleteWikiPage).toHaveBeenCalledWith("wiki-page"))
    expect(await screen.findByText("Wiki list")).toBeInTheDocument()
  })
})
