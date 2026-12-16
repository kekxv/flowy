import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import GanttChart from './GanttChart'
import { getScheduleRisk } from './scheduleRisk'
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string, opts?: unknown) => typeof opts === 'string' ? opts : key, i18n: { language: 'zh-CN', resolvedLanguage: 'zh-CN' } }) }))
const issue = { id: 'a', title: 'Export', status: 'open', issue_type: 'feature', priority: 'high', created_at: '2026-06-01', start_date: '2026-06-01', due_date: '2026-06-10', time_estimate_ms: 3600000, actual_time_ms: 7200000, schedule_order: 0, can_edit: true }
it('keeps overdue days separate from estimate overrun and ignores terminal/zero estimates', () => {
 expect(getScheduleRisk(issue, '2026-06-12')).toEqual({ overdueDays: 2, overEstimateMs: 3600000 })
 expect(getScheduleRisk({ ...issue, status: 'closed' }, '2026-06-12')).toEqual({ overdueDays: 0, overEstimateMs: 0 })
 expect(getScheduleRisk({ ...issue, due_date: '2026-06-12', time_estimate_ms: 0 }, '2026-06-12')).toEqual({ overdueDays: 0, overEstimateMs: 0 })
})
it('uses distinct row tones for active, waiting, completed and overdue tasks', () => {
 const { container } = render(<MemoryRouter><GanttChart milestones={[{ id: 'm', name: 'Release', issues: [
  { ...issue, id: 'active', status: 'in_progress', due_date: '2027-01-10', actual_time_ms: 0 },
  { ...issue, id: 'waiting', status: 'open', due_date: '2027-01-10', actual_time_ms: 0 },
  { ...issue, id: 'complete', status: 'resolved', due_date: '2026-01-10', actual_time_ms: 0 },
  { ...issue, id: 'overdue', status: 'open', due_date: '2026-01-10', actual_time_ms: 0 },
  { ...issue, id: 'overrun', status: 'open', due_date: '2027-01-10', actual_time_ms: 7200000 },
 ] }]} /></MemoryRouter>)
 expect(container.querySelector('.gantt-task-row--active')).toBeInTheDocument()
 expect(container.querySelector('.gantt-task-row--pending')).toBeInTheDocument()
 expect(container.querySelector('.gantt-task-row--done')).toBeInTheDocument()
 expect(container.querySelector('.gantt-task-row--overdue')).toBeInTheDocument()
 expect(container.querySelector('.gantt-task-row--overrun')).toBeInTheDocument()
})
it('shows issue type, time summaries and editable queue controls', () => {
 const onReorder = vi.fn()
 render(<MemoryRouter><GanttChart milestones={[{ id: 'm', name: 'Release', issues: [issue, { ...issue, id: 'b', title: 'Other' }] }]} onReorder={onReorder} /></MemoryRouter>)
 expect(screen.getAllByText('需求')).toHaveLength(4)
 fireEvent.click(screen.getAllByRole('button', { name: '移到队首' })[1]!)
 expect(onReorder).toHaveBeenCalledWith('m', 'b', 'top')
 expect(screen.getAllByText('Export')[0]?.parentElement?.parentElement?.textContent).toContain('预估 1h')
 expect(screen.getAllByText('Export')[0]?.parentElement?.parentElement?.textContent).toContain('已用 2h')
})
it('saves planned dates and estimate from the row editor', async () => {
 const onUpdate = vi.fn().mockResolvedValue(undefined)
 render(<MemoryRouter><GanttChart milestones={[{ id: 'm', name: 'Release', issues: [issue] }]} onUpdate={onUpdate} /></MemoryRouter>)
 fireEvent.click(screen.getByRole('button', { name: '编辑排期' }))
 fireEvent.change(screen.getByLabelText('开始日期'), { target: { value: '2026-06-02' } })
 fireEvent.change(screen.getByLabelText('预估工时（小时）'), { target: { value: '2.5' } })
 fireEvent.click(screen.getByRole('button', { name: '保存排期' }))
 expect(onUpdate).toHaveBeenCalledWith('a', { start_date: '2026-06-02', due_date: '2026-06-10', time_estimate_ms: 9000000 })
})
it('sets an end date from the planned start and number of scheduled days', async () => {
 const onUpdate = vi.fn().mockResolvedValue(undefined)
 render(<MemoryRouter><GanttChart milestones={[{ id: 'm', name: 'Release', issues: [issue] }]} onUpdate={onUpdate} /></MemoryRouter>)
 fireEvent.click(screen.getByRole('button', { name: '编辑排期' }))
 fireEvent.change(screen.getByLabelText('排期天数'), { target: { value: '3' } })
 fireEvent.click(screen.getByRole('button', { name: '保存排期' }))
 expect(onUpdate).toHaveBeenCalledWith('a', { start_date: '2026-06-01', due_date: '2026-06-03', time_estimate_ms: 3600000 })
})
it('marks undated issues unscheduled and never draws a fabricated plan bar', () => {
 const { container } = render(<MemoryRouter><GanttChart milestones={[{ id: 'm', name: 'Release', issues: [{ ...issue, start_date: null, due_date: null, can_edit: false }] }]} /></MemoryRouter>)
 expect(screen.getAllByText('未排期').length).toBeGreaterThan(0)
 expect(container.querySelector('[data-testid="issue-bar-a"]')).not.toBeInTheDocument()
 expect(container.innerHTML).not.toContain('NaN')
})

it('shows actual work even when no estimate was entered', () => {
 render(<MemoryRouter><GanttChart milestones={[{ id: 'm', name: 'Release', issues: [{ ...issue, time_estimate_ms: 0 }] }]} /></MemoryRouter>)
 expect(screen.getAllByText('Export')[0]?.parentElement?.parentElement?.textContent).toContain('已用 2h')
})
it('includes the last day of the month and clamps bars to the selected range', () => {
 vi.useFakeTimers()
 vi.setSystemTime(new Date('2026-06-15T12:00:00'))
 try {
  const { container } = render(<MemoryRouter><GanttChart milestones={[{ id: 'm', name: 'Release', issues: [{ ...issue, start_date: '2026-06-30', due_date: '2026-06-30' }] }]} /></MemoryRouter>)
  const bar = container.querySelector<HTMLElement>('[data-testid="issue-bar-a"]')!
  expect(parseFloat(bar.style.width)).toBeGreaterThan(0)
  expect(parseFloat(bar.style.left) + parseFloat(bar.style.width)).toBeLessThanOrEqual(100.001)
 } finally { vi.useRealTimers() }
})
it('shows collaborators with their roles and can collapse the milestone', () => {
 render(<MemoryRouter><GanttChart milestones={[{ id: 'm', name: 'Release', issues: [{ ...issue, assignees: [{ id: 'u', username: 'alice', display_name: 'Alice', roles: ['backend_dev', 'tester'] }] }] }]} /></MemoryRouter>)
 expect(screen.getAllByText(/Alice/).length).toBeGreaterThan(0)
 expect(screen.getAllByText(/backend_dev/)[0]).toBeInTheDocument()
 fireEvent.click(screen.getAllByRole('button', { name: '折叠任务' })[0]!)
 expect(screen.queryByText('Export')).not.toBeInTheDocument()
 fireEvent.click(screen.getAllByRole('button', { name: '展开任务' })[0]!)
 expect(screen.getAllByText('Export')).toHaveLength(2)
})
it('uses server queue boundaries when showing only a filtered page', () => {
 const move = vi.fn()
 render(<MemoryRouter><GanttChart milestones={[{ id: 'm', name: 'Release', issues: [{ ...issue, can_move_up: true, can_move_down: true }] }]} onReorder={move} /></MemoryRouter>)
 fireEvent.click(screen.getAllByRole('button', { name: '提前一位' })[0]!)
 expect(move).toHaveBeenCalledWith('m', 'a', 'up')
})

it('offers a mobile insert and defer control with touch-sized actions', () => {
 render(<MemoryRouter><GanttChart milestones={[{ id: 'm', name: 'Release', issues: [issue] }]} onStart={vi.fn()} onReorder={vi.fn()} /></MemoryRouter>)
 expect(screen.getAllByRole('button', { name: '延一位' }).length).toBeGreaterThan(0)
 expect(screen.getAllByRole('button', { name: '插队并开始' }).length).toBeGreaterThan(0)
 expect(screen.getAllByText('Export').length).toBe(2)
})
