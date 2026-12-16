import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import ScheduleWorkspace from './ScheduleWorkspace'
const mocks = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('../../api/client', () => ({ default: mocks }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string, fallback?: unknown) => typeof fallback === 'string' ? fallback : key, i18n: { language: 'zh' } }) }))
const milestones = [{ id: 'm', name: 'Release' }, { id: 'n', name: 'Other release' }]
const row = { id: 'b', title: 'Shared task', status: 'open', issue_type: 'feature', priority: 'high', can_edit: true, can_move_up: true, can_move_down: true, created_at: '2026-01-01', assignees: [] }
beforeEach(() => {
 mocks.get.mockReset(); mocks.post.mockReset()
 mocks.get.mockResolvedValue({ data: { items: [row], meta: { total: 120, page: 1, page_size: 50 }, participants: [{ id: 'u', username: 'alice', display_name: 'Alice', roles: ['tester'], task_count: 3 }] } })
 mocks.post.mockResolvedValue({ data: { ok: true } })
})
it('loads only one paged milestone and resets page on people or milestone filters', async () => {
 render(<MemoryRouter><ScheduleWorkspace milestones={milestones} /></MemoryRouter>)
 await screen.findAllByText('Shared task')
 expect(mocks.get).toHaveBeenCalledTimes(1)
 expect(mocks.get).toHaveBeenLastCalledWith('/milestones/m/schedule', { params: expect.objectContaining({ page: 1, page_size: 50 }) })
 fireEvent.click(screen.getByRole('button', { name: '下一页' }))
 await waitFor(() => expect(mocks.get).toHaveBeenLastCalledWith('/milestones/m/schedule', { params: expect.objectContaining({ page: 2 }) }))
 fireEvent.change(screen.getByLabelText('参与人'), { target: { value: 'u' } })
 await waitFor(() => expect(mocks.get).toHaveBeenLastCalledWith('/milestones/m/schedule', { params: expect.objectContaining({ page: 1, assignee_id: 'u' }) }))
 fireEvent.change(screen.getByLabelText('排期里程碑'), { target: { value: 'n' } })
 await waitFor(() => expect(mocks.get).toHaveBeenLastCalledWith('/milestones/n/schedule', { params: expect.objectContaining({ page: 1, assignee_id: '' }) }))
})
it('lets mobile users expand the secondary schedule filters', async () => {
 render(<MemoryRouter><ScheduleWorkspace milestones={milestones} /></MemoryRouter>)
 const toggle = screen.getByRole('button', { name: '更多筛选' })
 expect(toggle).toHaveAttribute('aria-expanded', 'false')
 fireEvent.click(toggle)
 expect(screen.getByRole('button', { name: '收起筛选' })).toHaveAttribute('aria-expanded', 'true')
})
it('keeps a fixed milestone selected and hides the milestone picker', async () => {
 render(<MemoryRouter><ScheduleWorkspace milestones={milestones} fixedMilestoneId="n" showSummary={false} /></MemoryRouter>)
 await screen.findAllByText('Shared task')
 expect(mocks.get).toHaveBeenCalledWith('/milestones/n/schedule', { params: expect.objectContaining({ page: 1 }) })
 expect(screen.queryByLabelText('排期里程碑')).not.toBeInTheDocument()
 expect(screen.queryByLabelText('项目排期')).not.toBeInTheDocument()
})
it('reorders the whole queue and then reloads the bounded page', async () => {
 render(<MemoryRouter><ScheduleWorkspace milestones={milestones} /></MemoryRouter>)
 await screen.findAllByText('Shared task')
 fireEvent.click(screen.getAllByRole('button', { name: '移到队首' })[0]!)
 await waitFor(() => expect(mocks.post).toHaveBeenCalledWith('/milestones/m/issues/b/reorder', { direction: 'top' }, { params: { return_rows: false } }))
 await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(2))
})

it('requires choosing replacement tasks when an assignee is at capacity', async () => {
 mocks.post.mockRejectedValueOnce({ response: { status: 409, data: { detail: { code: 'capacity_exceeded', limit: 3, people: [{ user_id: 'u', name: 'Alice', active_count: 3, required_replacements: 1, tasks: [{ id: 'old', title: 'Old task', can_replace: true }] }] } } } })
 render(<MemoryRouter><ScheduleWorkspace milestones={milestones} /></MemoryRouter>)
 await screen.findAllByText('Shared task')
 fireEvent.click(screen.getAllByRole('button', { name: '插队并开始' })[0]!)
 expect(await screen.findByRole('dialog', { name: '选择替代任务' })).toBeInTheDocument()
 expect(screen.getByLabelText(/Old task/)).toBeInTheDocument()
 fireEvent.click(screen.getByLabelText(/Old task/))
 fireEvent.click(screen.getByRole('button', { name: '确认插队' }))
 await waitFor(() => expect(mocks.post).toHaveBeenLastCalledWith('/milestones/m/issues/b/start', { replacement_ids: ['old'] }))
})
