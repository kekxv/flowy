import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, CalendarDays, RefreshCw, SlidersHorizontal, UsersRound } from 'lucide-react';
import api from '../../api/client';
import { updateIssue } from '../../api/issues';
import GanttChart, { type GanttItem, type GanttMilestone } from '../GanttChart';
import { getScheduleRisk } from '../scheduleRisk';

type Milestone = Omit<GanttMilestone, 'issues'>;
interface SchedulePage {
  items: GanttItem[];
  meta: { total: number; page: number; page_size: number };
  participants: NonNullable<GanttMilestone['participants']>;
}
interface CapacityPerson { user_id: string; name: string; active_count: number; required_replacements: number; tasks: Array<{ id: string; title: string; can_replace?: boolean }> }
interface CapacityIssue { code: 'capacity_exceeded'; limit: number; people: CapacityPerson[] }
const emptyPage: SchedulePage = { items: [], meta: { total: 0, page: 1, page_size: 50 }, participants: [] };

export default function ScheduleWorkspace({ milestones, fixedMilestoneId, showSummary = true }: { milestones: Milestone[]; fixedMilestoneId?: string; showSummary?: boolean }) {
  const { t } = useTranslation();
  const [selectedId, setSelectedId] = useState('');
  const milestone = milestones.find(item => item.id === (fixedMilestoneId ?? selectedId)) ?? milestones[0];
  const milestoneId = milestone?.id;
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [assignee, setAssignee] = useState('');
  const [kind, setKind] = useState('');
  const [status, setStatus] = useState('all');
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [page, setPage] = useState(1);
  const [version, setVersion] = useState(0);
  const [data, setData] = useState<SchedulePage>(emptyPage);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [insertion, setInsertion] = useState<{ milestoneId: string; issue: GanttItem; people: CapacityPerson[] } | null>(null);
  const [replacementIds, setReplacementIds] = useState<string[]>([]);
  const loadFailed = t('schedule.load_failed', '排期加载失败，请重试');
  const saveFailed = t('schedule.save_failed', '排期保存失败，请重试');
  const saved = t('schedule.saved', '排期已保存');
  const capacityTitle = t('schedule.capacity_title', '选择替代任务');
  const capacityError = t('schedule.capacity_error', '该成员已有 3 项进行中任务，请选择要退回待处理的任务。');

  useEffect(() => {
    const timer = setTimeout(() => { setSearch(query); setPage(1); }, 250);
    return () => clearTimeout(timer);
  }, [query]);
  useEffect(() => {
    if (!milestoneId) { setLoading(false); setData(emptyPage); return; }
    let active = true;
    setLoading(true); setError('');
    void api.get<SchedulePage>(`/milestones/${milestoneId}/schedule`, {
      params: { page, page_size: 50, q: search, assignee_id: assignee, issue_type: kind, status_scope: status },
    }).then(response => {
      if (!active) return;
      const pages = Math.max(1, Math.ceil(response.data.meta.total / 50));
      if (page > pages) { setPage(pages); return; }
      setData(response.data);
    }).catch(() => { if (active) { setData(emptyPage); setError(loadFailed); } })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [milestoneId, page, search, assignee, kind, status, version, loadFailed]);

  const mutate = async (action: () => Promise<unknown>) => {
    if (savingRef.current) return;
    savingRef.current = true; setSaving(true); setError(''); setMessage('');
    try { await action(); setVersion(value => value + 1); setMessage(saved); }
    catch (error) { setError(saveFailed); throw error; }
    finally { savingRef.current = false; setSaving(false); }
  };
  const totalPages = Math.max(1, Math.ceil(data.meta.total / 50));
  const overdueCount = data.items.filter(item => getScheduleRisk(item).overdueDays > 0).length;
  const startTask = async (id: string, issue: GanttItem, replacements: string[] = []) => {
    setError(''); setMessage('');
    try {
      await mutate(() => api.post(`/milestones/${id}/issues/${issue.id}/start`, { replacement_ids: replacements }));
      setInsertion(null); setReplacementIds([]);
    } catch (error) {
      const detail = (error as { response?: { data?: { detail?: CapacityIssue } } })?.response?.data?.detail;
      if (detail?.code === 'capacity_exceeded') {
        setError('');
        setInsertion({ milestoneId: id, issue, people: detail.people });
        setReplacementIds(replacements);
      }
    }
  };
  const canConfirmReplacement = !!insertion && insertion.people.every(person =>
    person.tasks.filter(task => replacementIds.includes(task.id) && task.can_replace !== false).length >= person.required_replacements
  );
  return <div className="space-y-4">
    {showSummary && <section className="hidden overflow-hidden rounded-xl border border-[var(--border-light)] bg-white p-2.5 shadow-[var(--shadow-sm)] sm:block sm:rounded-2xl sm:bg-gradient-to-br sm:from-white sm:via-white sm:to-[var(--primary-subtle)]/60 sm:p-5" aria-label={t('schedule.workspace_title', '项目排期')}>
      <div className="flex items-center justify-between gap-2 sm:items-start sm:gap-4">
        <div className="flex min-w-0 items-center gap-2 sm:items-start sm:gap-3">
          <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-[var(--primary-subtle)] text-[var(--primary)] sm:h-10 sm:w-10 sm:rounded-xl"><CalendarDays size={16} className="sm:hidden"/><CalendarDays size={19} className="hidden sm:block"/></span>
          <div className="min-w-0"><h2 className="truncate text-sm font-semibold tracking-tight text-[var(--text)] sm:text-base">{t('schedule.workspace_title', '项目排期')}</h2><p className="truncate text-[10px] text-[var(--text-muted)] sm:mt-1 sm:text-xs">{milestone?.name ?? t('schedule.choose_milestone', '选择里程碑查看任务安排')}</p></div>
        </div>
        <div className="hidden flex-wrap gap-2 sm:flex" aria-label={t('schedule.page_summary', '当前页概览')}>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-light)] bg-white/80 px-3 py-1.5 text-xs text-[var(--text-muted)]"><CalendarDays size={13}/>{data.meta.total} {t('schedule.tasks', '项任务')}</span>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-light)] bg-white/80 px-3 py-1.5 text-xs text-[var(--text-muted)]"><UsersRound size={13}/>{data.participants.length} {t('schedule.people', '位参与人')}</span>
          <span className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs ${overdueCount ? 'border-rose-200 bg-rose-50 text-rose-700' : 'border-emerald-200 bg-emerald-50 text-emerald-700'}`}><AlertTriangle size={13}/>{t('schedule.overdue_count', { count: overdueCount, defaultValue: `本页逾期 ${overdueCount} 项` })}</span>
        </div>
        <span className="shrink-0 text-right text-[10px] leading-4 text-[var(--text-muted)] sm:hidden">{data.meta.total} {t('schedule.tasks', '项任务')} · {data.participants.length} {t('schedule.people', '位参与人')}<br/><span className={overdueCount ? 'text-rose-700' : 'text-emerald-700'}>{t('schedule.overdue_count', { count: overdueCount, defaultValue: `本页逾期 ${overdueCount} 项` })}</span></span>
      </div>
    </section>}
    <div className="rounded-xl border border-[var(--border-light)] bg-white p-2.5 shadow-[var(--shadow-sm)] sm:rounded-2xl sm:p-4">
      <div className="mb-2 flex items-center justify-between gap-2 sm:mb-3"><h3 className="text-xs font-semibold text-[var(--text)]">{t('schedule.filters', '筛选任务')}</h3><span className="hidden text-[10px] text-[var(--text-faint)] sm:block">{t('schedule.page_limit', '每页最多 50 项')}</span><span className={`min-w-0 flex-1 truncate text-center text-[10px] sm:hidden ${overdueCount ? 'text-rose-700' : 'text-[var(--text-muted)]'}`}>{t('schedule.compact_summary', { tasks: data.meta.total, people: data.participants.length, overdue: overdueCount, defaultValue: `${data.meta.total}项 · ${data.participants.length}人 · 逾期${overdueCount}` })}</span><button aria-label={t('schedule.refresh', '刷新排期')} title={t('schedule.refresh', '刷新排期')} className="btn btn-outline btn-sm min-h-8 bg-white px-2 sm:hidden" type="button" disabled={loading || saving} onClick={() => setVersion(value => value + 1)}><RefreshCw size={13}/></button><button type="button" aria-expanded={filtersOpen} onClick={() => setFiltersOpen(value => !value)} className="inline-flex min-h-8 items-center gap-1.5 rounded-lg bg-[var(--bg-muted)] px-2.5 text-[11px] font-medium text-[var(--text-muted)] sm:hidden"><SlidersHorizontal size={13}/>{filtersOpen ? t('schedule.hide_filters', '收起筛选') : t('schedule.more_filters', '更多筛选')}</button></div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-2 sm:gap-3 lg:grid-cols-5">
      {!fixedMilestoneId && <label className="field"><span className="field-label">{t('schedule.milestone', '排期里程碑')}</span><select className="input" value={milestoneId ?? ''} onChange={event => { setSelectedId(event.target.value); setAssignee(''); setPage(1); }}>
        {milestones.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>}
      <label className="field"><span className="field-label">{t('schedule.search', '搜索任务')}</span><input type="search" className="input" value={query} onChange={event => setQuery(event.target.value)} /></label>
      <div className={`${filtersOpen ? 'grid' : 'hidden'} col-span-2 grid-cols-2 gap-2.5 sm:contents`}>
      <label className="field"><span className="field-label">{t('schedule.person', '参与人')}</span><select className="input" value={assignee} onChange={event => { setAssignee(event.target.value); setPage(1); }}>
        <option value="">{t('schedule.everyone', '全部人员')}</option><option value="unassigned">{t('schedule.unassigned', '未分配')}</option>
        {data.participants.map(person => <option key={person.id} value={person.id}>{person.display_name || person.username} ({person.task_count})</option>)}
      </select></label>
      <label className="field"><span className="field-label">{t('schedule.type_filter', '任务类型')}</span><select className="input" value={kind} onChange={event => { setKind(event.target.value); setPage(1); }}>
        <option value="">{t('common.all', '全部')}</option><option value="bug">{t('issues.type.bug', '问题')}</option><option value="feature">{t('issues.type.feature', '需求')}</option>
      </select></label>
      <label className="field"><span className="field-label">{t('schedule.status_filter', '任务状态')}</span><select className="input" value={status} onChange={event => { setStatus(event.target.value); setPage(1); }}>
        <option value="all">{t('common.all', '全部')}</option><option value="active">{t('schedule.active', '进行中任务')}</option><option value="terminal">{t('schedule.terminal', '已结束任务')}</option>
      </select></label>
      </div>
      </div>
    </div>
    <div className="hidden items-center justify-between gap-2 rounded-xl bg-[var(--bg-muted)]/70 px-3 py-2 text-xs text-[var(--text-muted)] sm:flex"><span className="max-w-4xl leading-relaxed">{t('schedule.queue_scope', '插队作用于整个里程碑队列。人员概览按整个里程碑统计，多人任务工时不重复累加。')}</span><button aria-label={t('schedule.refresh', '刷新排期')} title={t('schedule.refresh', '刷新排期')} className="btn btn-outline btn-sm min-h-9 bg-white px-3" type="button" disabled={loading || saving} onClick={() => setVersion(value => value + 1)}><RefreshCw size={13}/>{t('schedule.refresh', '刷新排期')}</button></div>
    {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
    {message && <p role="status" className="text-xs text-emerald-700">{message}</p>}
    {loading ? <p role="status" className="p-8 text-center text-sm text-[var(--text-muted)]">{t('common.loading', '加载中…')}</p> : <>
      <fieldset disabled={saving} className="min-w-0 border-0 p-0">
        <GanttChart milestones={milestone ? [{ ...milestone, issues: data.items, participants: data.participants }] : []}
          onReorder={async (id, issueId, direction) => { try { await mutate(() => api.post(`/milestones/${id}/issues/${issueId}/reorder`, { direction }, { params: { return_rows: false } })); } catch { /* Error is displayed above the chart. */ } }}
          onUpdate={async (issueId, patch) => { await mutate(() => updateIssue(issueId, patch)); }}
          onStart={async (id, issue) => startTask(id, issue)} />
      </fieldset>
      {milestone && data.items.length === 0 && !error && <p className="p-4 text-center text-sm text-[var(--text-muted)]">{t('schedule.no_matches', '没有符合条件的任务')}</p>}
      {milestone && <nav aria-label={t('schedule.pagination', '任务分页')} className="flex items-center justify-between gap-3 rounded-xl border border-[var(--border-light)] bg-white px-3 py-2 text-xs text-[var(--text-muted)] shadow-[var(--shadow-sm)]"><span>{data.meta.total} {t('schedule.tasks', '项任务')} · {page}/{totalPages}</span><div className="flex gap-2"><button type="button" className="btn btn-outline btn-sm min-h-9" disabled={page <= 1} onClick={() => setPage(value => value - 1)}>{t('schedule.previous', '上一页')}</button><button type="button" className="btn btn-outline btn-sm min-h-9" disabled={page >= totalPages} onClick={() => setPage(value => value + 1)}>{t('schedule.next', '下一页')}</button></div></nav>}
    </>}
    {insertion && <div className="fixed inset-0 z-[100] flex items-end justify-center bg-slate-950/45 p-0 sm:items-center sm:p-4" role="presentation">
      <section role="dialog" aria-modal="true" aria-labelledby="schedule-capacity-title" className="max-h-[90dvh] w-full overflow-y-auto rounded-t-2xl bg-white p-4 shadow-2xl sm:max-w-xl sm:rounded-2xl sm:p-6">
        <h2 id="schedule-capacity-title" className="text-base font-semibold">{capacityTitle}</h2>
        <p className="mt-2 text-sm text-[var(--text-muted)]">{capacityError}「{insertion.issue.title}」会排到队首。</p>
        <div className="my-4 space-y-4">{insertion.people.map(person => <div key={person.user_id} className="rounded-xl border border-[var(--border-light)] p-3"><p className="mb-2 text-sm font-medium">{person.name} · {person.active_count}/{3} · {t('schedule.replace_required', { count: person.required_replacements, defaultValue: `至少选择 ${person.required_replacements} 项` })}</p><div className="space-y-2">{person.tasks.map(task => <label key={`${person.user_id}-${task.id}`} className={`flex min-h-11 items-center gap-3 rounded-lg px-2 text-sm ${task.can_replace === false ? 'opacity-50' : ''}`}><input type="checkbox" disabled={task.can_replace === false} checked={replacementIds.includes(task.id)} onChange={event => setReplacementIds(previous => event.target.checked ? [...new Set([...previous, task.id])] : previous.filter(id => id !== task.id))} aria-label={`${person.name}: ${task.title}`} className="h-5 w-5"/><span>{task.title}</span>{task.can_replace === false && <span className="text-xs text-red-600">{t('schedule.no_permission', '无权限')}</span>}</label>)}</div></div>)}</div>
        {error && <p role="alert" className="mb-3 text-sm text-red-600">{error}</p>}
        <div className="sticky bottom-0 flex gap-2 bg-white pt-2"><button type="button" className="btn btn-outline min-h-11 flex-1" onClick={() => { setInsertion(null); setReplacementIds([]); }}>{t('common.cancel', '取消')}</button><button type="button" disabled={!canConfirmReplacement || saving} className="btn btn-primary min-h-11 flex-1" onClick={() => void startTask(insertion.milestoneId, insertion.issue, replacementIds)}>{t('schedule.confirm_insert', '确认插队')}</button></div>
      </section>
    </div>}
  </div>;
}
