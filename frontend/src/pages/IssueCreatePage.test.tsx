import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import IssueCreatePage from "./IssueCreatePage"

const apiMocks = vi.hoisted(() => ({ get: vi.fn() }))

vi.mock("../api/client", () => ({
  default: { get: apiMocks.get },
}))

vi.mock("../api/issues", () => ({
  createIssue: vi.fn(),
}))

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string, fallback?: string) => fallback ?? key }),
}))

describe("IssueCreatePage", () => {
  beforeEach(() => {
    apiMocks.get.mockResolvedValue({ data: [] })
  })

  it("previews the description Markdown before creating an issue", async () => {
    render(
      <MemoryRouter>
        <IssueCreatePage />
      </MemoryRouter>,
    )

    await waitFor(() => expect(apiMocks.get).toHaveBeenCalledWith("/users"))

    const description = screen.getByPlaceholderText(/## Summary\s+Describe\.\.\./)
    fireEvent.change(description, { target: { value: "# 复现步骤" } })
    fireEvent.click(screen.getByRole("button", { name: "Markdown 预览" }))

    expect(await screen.findByRole("heading", { name: "复现步骤" })).toBeInTheDocument()
  })
})

it("submits estimate hours as milliseconds and rejects a reversed date range", async () => {
  const { createIssue } = await import('../api/issues')
  vi.mocked(createIssue).mockResolvedValue({ id: 'new-issue' } as Awaited<ReturnType<typeof createIssue>>)
  const { container } = render(<MemoryRouter><IssueCreatePage /></MemoryRouter>)
  fireEvent.change(screen.getByPlaceholderText('Brief summary'), { target: { value: 'Plan work' } })
  fireEvent.change(screen.getByRole('spinbutton', { name: '预估工时（小时）' }), { target: { value: '1.5' } })
  const dates = container.querySelectorAll('input[type=date]')
  fireEvent.change(dates[0]!, { target: { value: '2026-06-10' } })
  fireEvent.change(dates[1]!, { target: { value: '2026-06-09' } })
  fireEvent.submit(container.querySelector('form')!)
  expect(await screen.findByRole('alert')).toHaveTextContent('截止日期不能早于开始日期')
  expect(createIssue).not.toHaveBeenCalled()
  fireEvent.change(dates[1]!, { target: { value: '2026-06-11' } })
  fireEvent.submit(container.querySelector('form')!)
  await waitFor(() => expect(createIssue).toHaveBeenCalledWith(expect.objectContaining({ time_estimate_ms: 5400000 })))
})
