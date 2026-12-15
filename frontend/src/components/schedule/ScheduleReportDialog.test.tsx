import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import ScheduleReportDialog from './ScheduleReportDialog'
const mocks = vi.hoisted(() => ({ post: vi.fn(), writeText: vi.fn() }))
vi.mock('../../api/client', () => ({ default: { post: mocks.post } }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string, fallback?: string) => fallback ?? key, i18n: { language: 'zh', resolvedLanguage: 'zh' } }) }))
beforeEach(() => {
 mocks.post.mockReset()
 mocks.post.mockResolvedValue({ data: { title: '周排期汇报', content: '# 自动报告\n\n完成 50%', generated_at: '2026-12-15T10:00:00Z', start_date: '2026-12-01', end_date: '2026-12-31', milestone_name: 'Release' } })
 Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: mocks.writeText.mockResolvedValue(undefined) } })
})
it('automatically displays a read-only report and exports the generated data', async () => {
 render(<ScheduleReportDialog milestones={[{ id: 'm', name: 'Release' }]} onClose={vi.fn()} />)
 expect(await screen.findByRole('heading', { name: '自动报告' })).toBeInTheDocument()
 expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
 fireEvent.change(screen.getByLabelText('报告模板'), { target: { value: 'milestone_delivery' } })
 fireEvent.change(screen.getByLabelText('开始日期'), { target: { value: '2026-12-01' } })
 fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2026-12-31' } })
 await waitFor(() => expect(mocks.post).toHaveBeenLastCalledWith('/milestones/m/reports/generate', { template_key: 'milestone_delivery', start_date: '2026-12-01', end_date: '2026-12-31', language: 'zh' }))
 await screen.findByRole('heading', { name: '自动报告' })
 fireEvent.click(screen.getByRole('button', { name: '复制报告' }))
 await waitFor(() => expect(mocks.writeText).toHaveBeenCalledWith('# 自动报告\n\n完成 50%'))
 expect(screen.getByRole('link', { name: '下载 Markdown' })).toHaveAttribute('href', `data:text/markdown;charset=utf-8,${encodeURIComponent('# 自动报告\n\n完成 50%')}`)
})
it('reports errors and automatically rejects invalid ranges without another request', async () => {
 mocks.post.mockRejectedValue(new Error('offline'))
 render(<ScheduleReportDialog milestones={[{ id: 'm', name: 'Release' }]} onClose={vi.fn()} />)
 expect(await screen.findByRole('alert')).toHaveTextContent('报告加载失败，请重试')
 fireEvent.change(screen.getByLabelText('开始日期'), { target: { value: '2026-12-31' } })
 fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2026-12-01' } })
 expect(await screen.findByRole('alert')).toHaveTextContent('结束日期不能早于开始日期')
 expect(mocks.post).toHaveBeenCalledTimes(1)
})
it('ignores outdated report requests after a template change', async () => {
 let resolveOld: (value: unknown) => void = () => {}
 mocks.post.mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
 render(<ScheduleReportDialog milestones={[{ id: 'm', name: 'Release' }]} onClose={vi.fn()} />)
 await waitFor(() => expect(mocks.post).toHaveBeenCalledTimes(1))
 fireEvent.change(screen.getByLabelText('报告模板'), { target: { value: 'risk_register' } })
 await screen.findByRole('heading', { name: '自动报告' })
 resolveOld({ data: { title: '旧报告', content: '# 旧报告' } })
 expect(screen.queryByRole('heading', { name: '旧报告' })).not.toBeInTheDocument()
})
