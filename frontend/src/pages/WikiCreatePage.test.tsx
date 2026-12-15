import { fireEvent, render, screen } from "@testing-library/react"
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom"
import { afterEach, expect, it, vi } from "vitest"

import WikiCreatePage from "./WikiCreatePage"

afterEach(() => vi.unstubAllGlobals())

const wikiMocks = vi.hoisted(() => ({
  createWikiPage: vi.fn(),
  getWikiUploadLimit: vi.fn(),
  uploadWikiFile: vi.fn(),
}))

vi.mock("../api/wiki", () => wikiMocks)
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (_key: string, fallback?: string) => fallback ?? _key }),
}))

it("does not limit file extensions in Wiki creation upload pickers", () => {
  wikiMocks.getWikiUploadLimit.mockResolvedValue({ limit: 5 * 1024 * 1024, limit_mb: 5 })
  render(<MemoryRouter><WikiCreatePage /></MemoryRouter>)

  for (const picker of document.querySelectorAll<HTMLInputElement>('input[type="file"]')) {
    expect(picker).not.toHaveAttribute("accept")
  }
})

it("provides a Markdown summary input", () => {
  wikiMocks.getWikiUploadLimit.mockResolvedValue({ limit: 5 * 1024 * 1024, limit_mb: 5 })
  render(<MemoryRouter><WikiCreatePage /></MemoryRouter>)

  expect(screen.getByLabelText("Summary (Markdown)")).toBeInTheDocument()
})

it("keeps a phone-sized preview in sync with the wiki editor", () => {
  vi.stubGlobal("innerWidth", 1440)
  wikiMocks.getWikiUploadLimit.mockResolvedValue({ limit: 5 * 1024 * 1024, limit_mb: 5 })
  render(<MemoryRouter><WikiCreatePage /></MemoryRouter>)

  fireEvent.change(screen.getByPlaceholderText("Enter page title..."), { target: { value: "Phone preview" } })
  fireEvent.change(screen.getByLabelText("Summary (Markdown)"), { target: { value: "A short summary" } })
  fireEvent.change(screen.getByPlaceholderText("Write your content in Markdown..."), { target: { value: "## Live content" } })

  const preview = screen.getByRole("complementary", { name: "手机页面实时预览" })
  expect(preview).toHaveTextContent("Phone preview")
  expect(preview).toHaveTextContent("A short summary")
  expect(preview).toHaveTextContent("Live content")
  expect(preview.parentElement).toBe(document.body)

  const header = preview.querySelector("header")!
  fireEvent.pointerDown(header, { pointerId: 1, clientX: 10, clientY: 10 })
  fireEvent.pointerMove(header, { pointerId: 1, clientX: 110, clientY: 130 })
  expect(preview).toHaveStyle({ left: "100px", top: "120px" })

  // Crossing into the narrow layout must discard floating coordinates and
  // return the preview to the editor, even after it has been dragged.
  vi.stubGlobal("innerWidth", 800)
  fireEvent(window, new Event("resize"))
  const inlinePreview = screen.getByRole("complementary", { name: "手机页面实时预览" })
  expect(inlinePreview.closest(".wiki-editor-layout")).toBeInTheDocument()
  expect(inlinePreview.style.left).toBe("")
  expect(inlinePreview.style.top).toBe("")
})

it("returns to the filtered wiki list when canceling creation", () => {
  function WikiListLocation() { return <p>{useLocation().search}</p> }
  wikiMocks.getWikiUploadLimit.mockResolvedValue({ limit: 5 * 1024 * 1024, limit_mb: 5 })
  render(<MemoryRouter initialEntries={[{ pathname: "/wiki/new", state: { from: "/wiki?q=guide&page=2" } }]}><Routes><Route path="/wiki/new" element={<WikiCreatePage />} /><Route path="/wiki" element={<WikiListLocation />} /></Routes></MemoryRouter>)
  fireEvent.click(screen.getByRole("button", { name: "Back" }))
  expect(screen.getByText("?q=guide&page=2")).toBeInTheDocument()
})
