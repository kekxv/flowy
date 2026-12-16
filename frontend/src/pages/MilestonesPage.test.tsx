import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import MilestonesPage from './MilestonesPage'
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn() }))
vi.mock('../api/client', () => ({ default: api }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string, fallback?: unknown) => typeof fallback === 'string' ? fallback : key, i18n: { language: 'zh', resolvedLanguage: 'zh' } }) }))
it('opens the gantt schedule by default', async () => {
 api.get.mockImplementation(async (path: string) => ({ data: path === '/milestones' ? [{ id: 'm', name: 'Release', status: 'open', total_issues: 0, closed_issues: 0, progress: 0, due_date: null }] : { items: [], meta: { total: 0, page: 1, page_size: 50 }, participants: [] } }))
 render(<MemoryRouter initialEntries={['/milestones']}><MilestonesPage /></MemoryRouter>)
 await screen.findByRole('region', { name: 'Release' })
 expect(api.get).toHaveBeenCalledWith('/milestones/m/schedule', { params: { page: 1, page_size: 50, q: '', assignee_id: '', issue_type: '', status_scope: 'all' } })
})
it('persists a queue move and refreshes both issue types in the saved order', async () => {
 let rows = [
  { id: 'a', title: 'Bug A', status: 'open', issue_type: 'bug', priority: 'high', can_edit: true, schedule_order: 0, created_at: '2026-01-01', time_estimate_ms: 0, actual_time_ms: 0 },
  { id: 'b', title: 'Feature B', status: 'open', issue_type: 'feature', priority: 'medium', can_edit: true, schedule_order: 1, created_at: '2026-01-02', time_estimate_ms: 0, actual_time_ms: 0 },
 ]
 api.get.mockImplementation(async (path: string) => ({ data: path === '/milestones' ? [{ id: 'm', name: 'Release', status: 'open', total_issues: 2, closed_issues: 0, progress: 0, due_date: null }] : { items: rows, meta: { total: 2, page: 1, page_size: 50 }, participants: [] } }))
 api.post.mockImplementation(async () => { rows = [{ ...rows[1]!, schedule_order: 0 }, { ...rows[0]!, schedule_order: 1 }]; return { data: rows } })
 render(<MemoryRouter initialEntries={['/milestones?view=gantt']}><MilestonesPage /></MemoryRouter>)
 const lane = await screen.findByRole('region', { name: 'Release' })
 await screen.findAllByText('Feature B')
 const moveToTopButtons = within(lane).getAllByRole('button', { name: '移到队首' }).filter(button => !(button as HTMLButtonElement).disabled)
 fireEvent.click(moveToTopButtons[0]!)
 await waitFor(() => expect(api.post).toHaveBeenCalledWith('/milestones/m/issues/b/reorder', { direction: 'top' }, { params: { return_rows: false } }))
 await waitFor(() => expect(within(screen.getByRole('region', { name: 'Release' })).getAllByRole('link').map(a => a.textContent).filter(a => a === 'Bug A' || a === 'Feature B')).toEqual(['Feature B', 'Bug A', 'Feature B', 'Bug A']))
 expect(await screen.findByRole('status')).toHaveTextContent('排期已保存')
})
