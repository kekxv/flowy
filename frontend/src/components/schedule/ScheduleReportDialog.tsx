import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Copy, Download, FileText, RefreshCw, X } from 'lucide-react';
import api from '../../api/client';
import MarkdownContent from '../MarkdownContent';

interface Report { title: string; content: string; generated_at: string; start_date: string; end_date: string; milestone_name: string }
function localDate(value: Date): string {
  return `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, '0')}-${String(value.getDate()).padStart(2, '0')}`;
}
export default function ScheduleReportDialog({ milestones, onClose }: { milestones: Array<{ id: string; name: string }>; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const dialog = useRef<HTMLDialogElement>(null);
  const today = new Date();
  const weekStart = new Date(today); weekStart.setDate(today.getDate() - ((today.getDay() + 6) % 7));
  const weekEnd = new Date(weekStart); weekEnd.setDate(weekStart.getDate() + 6);
  const [milestoneId, setMilestoneId] = useState(milestones[0]?.id ?? '');
  const [template, setTemplate] = useState('weekly_schedule');
  const [startDate, setStartDate] = useState(localDate(weekStart));
  const [endDate, setEndDate] = useState(localDate(weekEnd));
  const [language, setLanguage] = useState((i18n?.resolvedLanguage || i18n?.language || 'zh').startsWith('zh') ? 'zh' : 'en');
  const [report, setReport] = useState<Report | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [refreshVersion, setRefreshVersion] = useState(0);
  const invalidRange = t('schedule_report.invalid_range', '结束日期不能早于开始日期');
  const loadFailed = t('schedule_report.failed', '报告加载失败，请重试');
  useEffect(() => { if (dialog.current?.showModal) dialog.current.showModal(); }, []);
  useEffect(() => {
    let active = true;
    const valid = milestoneId && startDate && endDate && endDate >= startDate;
    setReport(null); setMessage(''); setError(''); setBusy(!!valid);
    if (!valid) {
      if (startDate && endDate && endDate < startDate) setError(invalidRange);
      return;
    }
    const timer = setTimeout(() => {
      void api.post<Report>(`/milestones/${milestoneId}/reports/generate`, { template_key: template, start_date: startDate, end_date: endDate, language })
        .then(response => { if (active) setReport(response.data); })
        .catch(() => { if (active) setError(loadFailed); })
        .finally(() => { if (active) setBusy(false); });
    }, 200);
    return () => { active = false; clearTimeout(timer); };
  }, [milestoneId, template, startDate, endDate, language, refreshVersion, invalidRange, loadFailed]);
  useEffect(() => {
    const timer = setInterval(() => { if (!document.hidden) setRefreshVersion(value => value + 1); }, 60_000);
    const refresh = () => { if (!document.hidden) setRefreshVersion(value => value + 1); };
    window.addEventListener('focus', refresh);
    return () => { clearInterval(timer); window.removeEventListener('focus', refresh); };
  }, []);
  const content = report?.content ?? '';
  return <dialog ref={dialog} open={typeof HTMLDialogElement === 'undefined' || !HTMLDialogElement.prototype.showModal ? true : undefined} aria-labelledby="schedule-report-heading" onCancel={onClose} className="m-auto max-h-[92vh] w-[min(1100px,96vw)] overflow-auto rounded-2xl border border-[var(--border)] bg-[var(--bg-card,#fff)] p-0 shadow-2xl backdrop:bg-slate-950/40">
    <header className="flex items-center justify-between border-b border-[var(--border-light)] px-5 py-4"><h2 id="schedule-report-heading" className="flex items-center gap-2 text-base font-semibold"><FileText size={18}/>{t('schedule_report.title', '排期报告')}</h2><button type="button" onClick={onClose} aria-label={t('common.close', '关闭')} className="btn btn-ghost btn-sm"><X size={16}/></button></header>
    <div className="space-y-4 p-5">
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="field"><span className="field-label">{t('schedule_report.milestone', '里程碑')}</span><select value={milestoneId} onChange={e => setMilestoneId(e.target.value)} className="input">{milestones.map(m => <option key={m.id} value={m.id}>{m.name}</option>)}</select></label>
        <label className="field"><span className="field-label">{t('schedule_report.template', '报告模板')}</span><select value={template} onChange={e => setTemplate(e.target.value)} className="input"><option value="weekly_schedule">{t('schedule_report.weekly', '周排期汇报')}</option><option value="milestone_delivery">{t('schedule_report.delivery', '里程碑交付报告')}</option><option value="risk_register">{t('schedule_report.risk', '逾期与超支风险清单')}</option></select></label>
        <label className="field"><span className="field-label">{t('schedule_report.language', '报告语言')}</span><select value={language} onChange={e => setLanguage(e.target.value)} className="input"><option value="zh">中文</option><option value="en">English</option></select></label>
        <label className="field"><span className="field-label">{t('schedule_report.start', '开始日期')}</span><input type="date" value={startDate} onChange={e => setStartDate(e.target.value)} className="input"/></label>
        <label className="field"><span className="field-label">{t('schedule_report.end', '结束日期')}</span><input type="date" value={endDate} onChange={e => setEndDate(e.target.value)} className="input"/></label>
        <button type="button" disabled={busy || !milestoneId || !startDate || !endDate} onClick={() => setRefreshVersion(value => value + 1)} className="btn btn-primary self-end"><RefreshCw size={14}/>{busy ? t('common.loading', '加载中…') : t('schedule_report.refresh', '刷新报告')}</button>
      </div>
      <p className="text-xs leading-relaxed text-[var(--text-muted)]">{t('schedule_report.scope', '报告由模板和实时排期数据自动汇总，只读展示；切换条件后自动更新，每分钟刷新。未排期任务单列，工时为累计已记录工时。')}</p>
      {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
      {report && <>
        <p className="text-xs text-[var(--text-muted)]">{report.milestone_name} · {report.start_date} → {report.end_date} · {report.generated_at}</p>
        <section aria-label={t('schedule_report.preview', '报告展示')} className="max-h-[60vh] overflow-auto rounded-lg border border-[var(--border-light)] bg-white p-6"><MarkdownContent className="prose prose-sm max-w-none">{content}</MarkdownContent></section>
        <div className="flex justify-end gap-2"><button type="button" className="btn btn-outline btn-sm" onClick={async () => { try { await navigator.clipboard.writeText(content); setMessage(t('schedule_report.copied', '报告已复制')); } catch { setError(t('schedule_report.copy_failed', '复制失败，请手动复制报告内容')); } }}><Copy size={13}/>{t('schedule_report.copy', '复制报告')}</button><a href={`data:text/markdown;charset=utf-8,${encodeURIComponent(content)}`} download={`${report.title.replace(/[\\/:*?"<>|]/g, '_')}-${report.start_date}.md`} className="btn btn-primary btn-sm"><Download size={13}/>{t('schedule_report.download', '下载 Markdown')}</a></div>
      </>}
      {message && <p role="status" className="text-xs text-emerald-700">{message}</p>}
    </div>
  </dialog>;
}
