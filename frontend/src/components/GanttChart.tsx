import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowDown, ArrowUp, ChevronDown, ChevronRight, Pencil, Pin, Play, Save, UserRoundPen, X } from "lucide-react";
import { getScheduleRisk } from "./scheduleRisk";

export interface GanttItem {
  id: string;
  title: string;
  status: string;
  issue_type?: string;
  priority?: string;
  start_date?: string | null;
  due_date?: string | null;
  created_at: string;
  schedule_order?: number;
  time_estimate_ms?: number;
  actual_time_ms?: number;
  can_edit?: boolean;
  can_move_up?: boolean;
  can_move_down?: boolean;
  can_start?: boolean;
  assignees?: Array<{ id: string; username: string; display_name: string; roles: string[] }>;
}

export interface GanttMilestone {
  id: string;
  name: string;
  start_date?: string | null;
  due_date?: string | null;
  progress?: number;
  issues: GanttItem[];
  participants?: Array<{ id: string; username: string; display_name: string; roles: string[]; task_count: number }>;
}

type Direction = "up" | "down" | "top";
type IssuePatch = { start_date: string | null; due_date: string | null; time_estimate_ms: number };
const terminalStatuses = new Set(["closed", "resolved", "cancelled", "rejected"]);
const dayMs = 24 * 60 * 60 * 1000;

function dateValue(value?: string | null): number | null {
  if (!value) return null;
  const date = value.slice(0, 10);
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  if (!match) return null;
  const parsed = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  if (parsed.getFullYear() !== Number(match[1]) || parsed.getMonth() !== Number(match[2]) - 1 || parsed.getDate() !== Number(match[3])) return null;
  return parsed.getTime();
}

function formatHours(ms: number): string {
  const hours = ms / 3_600_000;
  return `${Number.isInteger(hours) ? hours : hours.toFixed(1)}h`;
}

function dateLabel(value: number, language: string): string {
  return new Date(value).toLocaleDateString(language, { month: "short", day: "numeric" });
}

export default function GanttChart({
  milestones,
  onReorder,
  onUpdate,
  onStart,
}: {
  milestones: GanttMilestone[];
  onReorder?: (milestoneId: string, issueId: string, direction: Direction) => void | Promise<void>;
  onUpdate?: (issueId: string, patch: IssuePatch) => void | Promise<void>;
  onStart?: (milestoneId: string, issue: GanttItem) => void | Promise<void>;
}) {
  const { t, i18n } = useTranslation();
  const [rangeMode, setRangeMode] = useState<"month" | "quarter" | "all">("month");
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const todayValue = today.getTime();
  const dates = milestones.flatMap((milestone) => [
    dateValue(milestone.start_date),
    dateValue(milestone.due_date),
    ...milestone.issues.flatMap((issue) => [dateValue(issue.start_date), dateValue(issue.due_date)]),
  ]).filter((value): value is number => value !== null);
  const monthStart = new Date(today.getFullYear(), today.getMonth(), 1).getTime();
  const monthEnd = new Date(today.getFullYear(), today.getMonth() + 1, 1).getTime() - dayMs;
  const quarterStart = new Date(today.getFullYear(), Math.floor(today.getMonth() / 3) * 3, 1).getTime();
  const quarterEnd = new Date(today.getFullYear(), Math.floor(today.getMonth() / 3) * 3 + 3, 1).getTime() - dayMs;
  const start = rangeMode === "month" ? monthStart : rangeMode === "quarter" ? quarterStart : Math.min(...dates, todayValue - 7 * dayMs);
  const end = rangeMode === "month" ? monthEnd : rangeMode === "quarter" ? quarterEnd : Math.max(...dates, todayValue + 21 * dayMs, start + 28 * dayMs);
  const span = Math.max(end - start + dayMs, dayMs);
  const left = (value: number) => `${Math.min(100, Math.max(0, ((value - start) / span) * 100))}%`;
  const width = (from: number, to: number) => {
    const visibleFrom = Math.max(0, ((from - start) / span) * 100);
    const visibleTo = Math.min(100, ((to - start) / span) * 100);
    const visibleWidth = Math.max(0, visibleTo - visibleFrom);
    const minimum = to > from && visibleWidth > 0 ? Math.min(1.2, 100 - visibleFrom) : 0;
    return `${Math.max(visibleWidth, minimum)}%`;
  };
  const ticks = Array.from({ length: 5 }, (_, index) => start + (span / 4) * index);
  const lang = i18n?.resolvedLanguage || i18n?.language || "zh-CN";
  const todayX = left(todayValue);

  return (
    <div className="gantt-card overflow-visible rounded-2xl border border-[var(--border-light)] bg-white p-3 shadow-[var(--shadow-sm)] sm:p-4 md:max-h-[72vh] md:overflow-auto">
      <div className="min-w-0 md:min-w-[920px]">
        <div className="mb-3 hidden items-center justify-between gap-2 md:flex" role="group" aria-label={t("milestones.time_range", "时间范围")}>
          <span className="hidden text-xs font-semibold text-[var(--text)] sm:block">{t("schedule.timeline", "任务时间线")}</span>
          <div className="ml-auto flex rounded-lg bg-[var(--bg-muted)] p-1">{(["month", "quarter", "all"] as const).map((mode) => <button key={mode} type="button" aria-pressed={rangeMode === mode} onClick={() => setRangeMode(mode)} className={`rounded-md px-2.5 py-1.5 text-[10px] transition-colors ${rangeMode === mode ? "bg-white font-semibold text-[var(--primary)] shadow-sm" : "text-[var(--text-muted)] hover:text-[var(--text)]"}`}>{t(`schedule.range.${mode}`, mode === "month" ? "本月" : mode === "quarter" ? "本季度" : "全范围")}</button>)}</div>
        </div>
        <div className="gantt-sticky-head mb-3 hidden grid-cols-[300px_1fr] border-b border-[var(--border-light)] pb-2 md:grid">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">{t("milestones.schedule_task", "任务 / 类型 / 优先级")}</span>
          <div className="relative h-4">{ticks.map((tick) => <span key={tick} className="absolute -translate-x-1/2 whitespace-nowrap text-[10px] text-[var(--text-faint)]" style={{ left: left(tick) }}>{dateLabel(tick, lang)}</span>)}</div>
        </div>
        {milestones.length === 0 && <p className="py-10 text-center text-sm text-[var(--text-muted)]">{t("milestones.no_schedule", "当前没有可显示的里程碑排期")}</p>}
        {milestones.map((milestone) => {
          const itemDates = milestone.issues.flatMap((issue) => [dateValue(issue.start_date), dateValue(issue.due_date)]).filter((value): value is number => value !== null);
          const milestoneStart = dateValue(milestone.start_date) ?? (itemDates.length ? Math.min(...itemDates) : null);
          const milestoneEnd = dateValue(milestone.due_date) ?? (itemDates.length ? Math.max(...itemDates) : null);
          const active = milestone.issues.filter((issue) => !terminalStatuses.has(issue.status));
          const orderedIssues = [...milestone.issues].sort((a, b) =>
            Number(terminalStatuses.has(a.status)) - Number(terminalStatuses.has(b.status)) ||
            (a.schedule_order ?? 0) - (b.schedule_order ?? 0) || a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id),
          );
          const mobileRows = orderedIssues.map((issue) => {
            const orderIndex = active.findIndex((candidate) => candidate.id === issue.id);
            const isTerminal = terminalStatuses.has(issue.status);
            const risk = getScheduleRisk(issue, today);
            const issueStart = dateValue(issue.start_date) ?? dateValue(issue.due_date);
            const issueEnd = dateValue(issue.due_date) ?? issueStart;
            return <MobileIssueCard key={issue.id} milestone={milestone} issue={issue} start={issueStart} end={issueEnd}
              risk={risk} canEdit={!!issue.can_edit} canMove={!isTerminal && !!issue.can_edit}
              atTop={issue.can_move_up === undefined ? orderIndex <= 0 : !issue.can_move_up}
              atBottom={issue.can_move_down === undefined ? orderIndex === active.length - 1 : !issue.can_move_down}
              onReorder={onReorder} onStart={onStart} onUpdate={onUpdate} />;
          });
          return (
            <section key={milestone.id} className="relative border-b border-[var(--border-light)] py-3 last:border-0" aria-label={milestone.name}>
              <div className="mb-3 rounded-xl bg-[var(--bg-muted)]/60 px-2 md:hidden">
                <div className="flex items-center gap-2">
                  <button type="button" aria-label={collapsed.has(milestone.id) ? t("schedule.expand", "展开任务") : t("schedule.collapse", "折叠任务")} onClick={() => setCollapsed(previous => { const next = new Set(previous); if (next.has(milestone.id)) next.delete(milestone.id); else next.add(milestone.id); return next; })} className="grid min-h-10 min-w-10 place-items-center rounded-lg text-[var(--text-muted)]">{collapsed.has(milestone.id) ? <ChevronRight size={18}/> : <ChevronDown size={18}/>}</button>
                  <Link to={`/milestones/${milestone.id}`} className="min-w-0 flex-1 truncate py-2 text-sm font-semibold text-[var(--text)]">{milestone.name}</Link>
                  <span className="rounded-full bg-white px-2 py-1 text-[10px] font-semibold text-[var(--primary)]">{milestone.progress ?? 0}%</span>
                </div>
                <div className="mb-2 ml-12 h-1 overflow-hidden rounded-full bg-white"><span className="block h-full rounded-full bg-[var(--primary)] transition-[width]" style={{ width: `${Math.max(0, Math.min(100, milestone.progress ?? 0))}%` }}/></div>
              </div>
              <div className="hidden md:block">
              <div className="pointer-events-none absolute bottom-0 left-[210px] md:left-[300px] right-0 top-0 z-0" aria-label={t("milestones.today", "今天")}><div className="absolute bottom-0 top-0 border-l border-dashed border-sky-400/60" style={{ left: todayX }} /></div>
              <div className="relative z-[1] grid grid-cols-[210px_1fr] md:grid-cols-[300px_1fr] items-center gap-3">
                <div className="flex min-w-0 items-center gap-1"><button type="button" aria-label={collapsed.has(milestone.id) ? t("schedule.expand", "展开任务") : t("schedule.collapse", "折叠任务")} onClick={() => setCollapsed(previous => { const next = new Set(previous); if (next.has(milestone.id)) next.delete(milestone.id); else next.add(milestone.id); return next; })} className="shrink-0 text-[var(--text-faint)]">{collapsed.has(milestone.id) ? <ChevronRight size={14}/> : <ChevronDown size={14}/>}</button><Link to={`/milestones/${milestone.id}`} className="truncate text-[13px] font-semibold text-[var(--text)] hover:text-[var(--primary)]">{milestone.name}<span className="ml-2 text-[10px] font-normal text-[var(--text-faint)]">{milestone.progress ?? 0}%</span></Link></div>
                <TimelineBar start={milestoneStart} end={milestoneEnd} left={left} width={width} className="bg-[var(--primary)]/20" />
              </div>
              {!collapsed.has(milestone.id) && milestone.participants && <div className="relative z-[1] ml-[210px] md:ml-[300px] mt-2 flex flex-wrap gap-2 text-[10px]">{milestone.participants.map(person => <span key={person.id} className="rounded-full bg-[var(--bg-muted)] px-2 py-1 text-[var(--text-muted)]">{person.display_name || person.username} · {person.task_count} {t("schedule.tasks", "项任务")} · {person.roles.map(role => t(`roles.${role}`, role)).join("/")}</span>)}</div>}
              {!collapsed.has(milestone.id) && orderedIssues.map((issue) => {
                const orderIndex = active.findIndex((candidate) => candidate.id === issue.id);
                const isTerminal = terminalStatuses.has(issue.status);
                const risk = getScheduleRisk(issue, today);
                const issueStart = dateValue(issue.start_date) ?? dateValue(issue.due_date);
                const issueEnd = dateValue(issue.due_date) ?? issueStart;
                return <IssueRow key={issue.id} milestone={milestone} issue={issue} issueStart={issueStart} issueEnd={issueEnd} risk={risk} left={left} width={width} canMove={!isTerminal && !!issue.can_edit} canEdit={!!issue.can_edit} atTop={issue.can_move_up === undefined ? orderIndex <= 0 : !issue.can_move_up} atBottom={issue.can_move_down === undefined ? orderIndex === active.length - 1 : !issue.can_move_down} onReorder={onReorder} onUpdate={onUpdate} onStart={onStart} />;
              })}
              </div>
              {!collapsed.has(milestone.id) && <div className="space-y-2 md:hidden">{mobileRows}</div>}
            </section>
          );
        })}
      </div>
    </div>
  );
}

function IssueRow({ milestone, issue, issueStart, issueEnd, risk, left, width, canMove, canEdit, atTop, atBottom, onReorder, onUpdate, onStart }: {
  milestone: GanttMilestone;
  issue: GanttItem;
  issueStart: number | null;
  issueEnd: number | null;
  risk: { overdueDays: number; overEstimateMs: number };
  left: (value: number) => string;
  width: (from: number, to: number) => string;
  canMove: boolean;
  canEdit: boolean;
  atTop: boolean;
  atBottom: boolean;
  onReorder?: (milestoneId: string, issueId: string, direction: Direction) => void | Promise<void>;
  onUpdate?: (issueId: string, patch: IssuePatch) => void | Promise<void>;
  onStart?: (milestoneId: string, issue: GanttItem) => void | Promise<void>;
}) {
  const { t, i18n } = useTranslation();
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [startDate, setStartDate] = useState(issue.start_date?.slice(0, 10) ?? "");
  const [dueDate, setDueDate] = useState(issue.due_date?.slice(0, 10) ?? "");
  const [estimateHours, setEstimateHours] = useState(issue.time_estimate_ms ? String(issue.time_estimate_ms / 3_600_000) : "");
  const [error, setError] = useState("");
  const isFeature = issue.issue_type === "feature";
  const isTerminal = terminalStatuses.has(issue.status);
  const actualMs = issue.actual_time_ms ?? 0;
  const estimateMs = issue.time_estimate_ms ?? 0;
  const remainingMs = Math.max(0, estimateMs - actualMs);
  const completed = issue.status === "closed" || issue.status === "resolved";
  const rowTone = completed ? "done" : risk.overdueDays > 0 ? "overdue" : risk.overEstimateMs > 0 ? "overrun" : issue.status === "in_progress" ? "active" : "pending";
  const lang = i18n?.resolvedLanguage || i18n?.language || "zh-CN";
  const plannedStart = issueStart !== null ? dateLabel(issueStart, lang) : "";
  const plannedEnd = issueEnd !== null ? dateLabel(issueEnd, lang) : "";

  const save = async () => {
    if (!onUpdate) return;
    if (startDate && dueDate && dueDate < startDate) {
      setError(t("schedule.invalid_range", "截止日期不能早于开始日期"));
      return;
    }
    setSaving(true);
    setError("");
    try {
      await onUpdate(issue.id, {
        start_date: startDate || null,
        due_date: dueDate || null,
        time_estimate_ms: Math.round(Number(estimateHours || 0) * 3_600_000),
      });
      setEditing(false);
    } catch {
      setError(t("common.error", "保存失败，请重试"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className={`gantt-task-row group relative z-[1] mt-2 grid grid-cols-[210px_1fr] items-center gap-3 rounded-xl px-2 py-2 transition-colors md:grid-cols-[300px_1fr] gantt-task-row--${rowTone}`}>
      <div className="gantt-task-label min-w-0 pl-3">
        <div className="flex min-w-0 items-center gap-1.5">
          <span className={`shrink-0 rounded-md px-1.5 py-0.5 text-[9px] font-semibold ${isFeature ? "bg-violet-50 text-violet-700" : "bg-amber-50 text-amber-700"}`}>{t(isFeature ? "issues.type.feature" : "issues.type.bug", isFeature ? "需求" : "问题")}</span>
          <Link to={`/issues/${issue.id}`} className="truncate text-[12px] font-medium text-[var(--text)] hover:text-[var(--primary)]">{issue.title}</Link>
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[10px] text-[var(--text-faint)]">
          <span>{t(`issues.priority.${issue.priority ?? "medium"}`, issue.priority ?? "medium")}</span><span>·</span>
          <span>{t(`issues.status.${issue.status}`, issue.status)}</span>
          {issue.assignees?.length ? <span className="inline-flex items-center gap-1">· {issue.assignees.slice(0, 3).map(person => <span key={person.id} title={`${person.display_name || person.username}: ${person.roles.map(role => t(`roles.${role}`, role)).join("/")}`} className="rounded bg-indigo-50 px-1 text-[9px] text-indigo-700">{person.display_name || person.username} · {person.roles.map(role => t(`roles.${role}`, role)).join("/")}</span>)}{issue.assignees.length > 3 && `+${issue.assignees.length - 3}`}</span> : <span>· {t("schedule.unassigned", "未分配")}</span>}
          {issueStart === null && issueEnd === null ? <span className="rounded bg-slate-100 px-1 text-slate-600">{t("schedule.unscheduled", "未排期")}</span> : <span>{plannedStart}{plannedStart !== plannedEnd ? ` – ${plannedEnd}` : ""}</span>}
          <span>·</span><span>{t("schedule.estimate_short", "预估")} {estimateMs > 0 ? formatHours(estimateMs) : t("schedule.not_estimated", "未预估")}</span><span>{t("schedule.actual_short", "已用")} {formatHours(actualMs)}</span>{estimateMs > 0 && <span>{t("schedule.remaining_short", "剩余")} {formatHours(remainingMs)}</span>}
          {risk.overdueDays > 0 && <span role="status" className="rounded bg-red-50 px-1 text-red-700">{t("schedule.overdue_days", { count: risk.overdueDays, defaultValue: `逾期 ${risk.overdueDays} 天` })}</span>}
          {risk.overEstimateMs > 0 && <span role="status" className="rounded bg-orange-50 px-1 text-orange-700">{t("schedule.over_estimate", { hours: formatHours(risk.overEstimateMs), defaultValue: `超出 ${formatHours(risk.overEstimateMs)}` })}</span>}
        </div>
        {canMove && <div className="mt-1 flex items-center gap-1">
          <button type="button" disabled={atTop} aria-label={t("schedule.move_up", "提前一位")} onClick={() => void onReorder?.(milestone.id, issue.id, "up")} className="rounded p-0.5 text-[var(--text-faint)] hover:bg-[var(--bg-muted)] disabled:opacity-35"><ArrowUp size={12}/></button>
          <button type="button" disabled={atBottom} aria-label={t("schedule.defer", "延一位")} onClick={() => void onReorder?.(milestone.id, issue.id, "down")} className="rounded p-0.5 text-[var(--text-faint)] hover:bg-[var(--bg-muted)] disabled:opacity-35"><ArrowDown size={12}/></button>
          <button type="button" disabled={atTop} aria-label={t("schedule.move_top", "移到队首")} onClick={() => void onReorder?.(milestone.id, issue.id, "top")} className="rounded p-0.5 text-[var(--text-faint)] hover:bg-[var(--bg-muted)] disabled:opacity-35"><Pin size={12}/></button>
          {canEdit && !isTerminal && issue.status !== "in_progress" && <button type="button" aria-label={t("schedule.start_insert", "插队并开始")} onClick={() => void onStart?.(milestone.id, issue)} className="inline-flex min-h-7 items-center gap-1 rounded-md bg-[var(--primary-subtle)] px-2 text-[10px] font-semibold text-[var(--primary)] hover:bg-blue-100"><Play size={11} fill="currentColor"/>{t("schedule.quick_start", "开始并置顶")}</button>}
          {canEdit && <Link to={`/issues/${issue.id}/edit`} aria-label={t("schedule.manage_people", "管理负责人")} title={t("schedule.manage_people", "管理负责人")} className="rounded p-0.5 text-[var(--text-faint)] hover:bg-[var(--bg-muted)]"><UserRoundPen size={12}/></Link>}
          {canEdit && onUpdate && <button type="button" aria-label={t("schedule.edit", "编辑排期")} onClick={() => setEditing(!editing)} className="rounded p-0.5 text-[var(--text-faint)] hover:bg-[var(--bg-muted)]">{editing ? <X size={12}/> : <Pencil size={12}/>}</button>}
        </div>}
        {canEdit && !canMove && <div className="mt-1 flex items-center gap-1">{onUpdate && <button type="button" aria-label={t("schedule.edit", "编辑排期")} onClick={() => setEditing(!editing)} className="rounded p-0.5 text-[var(--text-faint)] hover:bg-[var(--bg-muted)]">{editing ? <X size={12}/> : <Pencil size={12}/>}</button>}<Link to={`/issues/${issue.id}/edit`} aria-label={t("schedule.manage_people", "管理负责人")} title={t("schedule.manage_people", "管理负责人")} className="rounded p-0.5 text-[var(--text-faint)] hover:bg-[var(--bg-muted)]"><UserRoundPen size={12}/></Link></div>}
      </div>
      <TimelineBar start={issueStart} end={issueEnd} left={left} width={width} className={terminalStatuses.has(issue.status) ? "bg-emerald-500" : risk.overdueDays > 0 ? "bg-red-500" : risk.overEstimateMs > 0 ? "bg-orange-500" : "bg-[var(--primary)]"} itemId={issue.id} />
      {editing && <div className="gantt-edit-panel col-span-2 grid grid-cols-2 gap-3 rounded-xl border border-blue-100 bg-white p-3 shadow-sm md:grid-cols-4">
        <label className="field"><span className="field-label">{t("schedule.start_date", "开始日期")}</span><input aria-label={t("schedule.start_date", "开始日期")} type="date" value={startDate} onChange={(event) => setStartDate(event.target.value)} className="input" /></label>
        <label className="field"><span className="field-label">{t("schedule.duration_days", "排期天数")}</span><input aria-label={t("schedule.duration_days", "排期天数")} type="number" min="1" step="1" value={startDate && dueDate ? Math.max(1, Math.round((Date.parse(`${dueDate}T00:00:00`) - Date.parse(`${startDate}T00:00:00`)) / dayMs) + 1) : ""} onChange={(event) => { const days = Math.max(1, Number(event.target.value) || 1); if (startDate) { const end = new Date(Date.parse(`${startDate}T00:00:00`) + (days - 1) * dayMs); setDueDate(`${end.getFullYear()}-${String(end.getMonth() + 1).padStart(2, "0")}-${String(end.getDate()).padStart(2, "0")}`); } }} className="input" /></label>
        <label className="field"><span className="field-label">{t("schedule.due_date", "结束日期")}</span><input aria-label={t("schedule.due_date", "截止日期")} type="date" value={dueDate} onChange={(event) => setDueDate(event.target.value)} className="input" /></label>
        <label className="field"><span className="field-label">{t("schedule.estimate_hours", "预估工时（小时）")}</span><input aria-label={t("schedule.estimate_hours", "预估工时（小时）")} type="number" min="0" step="0.25" value={estimateHours} onChange={(event) => setEstimateHours(event.target.value)} className="input" /></label>
        <div className="col-span-2 flex items-center justify-between gap-2 md:col-span-4">{error && <p role="alert" className="text-xs text-red-600">{error}</p>}<span className="ml-auto flex gap-2"><button type="button" disabled={saving} onClick={() => setEditing(false)} className="btn btn-outline btn-sm">{t("common.cancel", "取消")}</button><button type="button" disabled={saving} onClick={() => void save()} className="btn btn-primary btn-sm"><Save size={13}/>{t("schedule.save", "保存排期")}</button></span></div>
      </div>}
    </div>
  );
}

function MobileIssueCard({ milestone, issue, start, end, risk, canEdit, canMove, atTop, atBottom, onReorder, onStart, onUpdate }: {
  milestone: GanttMilestone; issue: GanttItem; start: number | null; end: number | null;
  risk: { overdueDays: number; overEstimateMs: number }; canEdit: boolean; canMove: boolean;
  atTop: boolean; atBottom: boolean;
  onReorder?: (milestoneId: string, issueId: string, direction: Direction) => void | Promise<void>;
  onStart?: (milestoneId: string, issue: GanttItem) => void | Promise<void>;
  onUpdate?: (issueId: string, patch: IssuePatch) => void | Promise<void>;
}) {
  const { t, i18n } = useTranslation();
  const [editing, setEditing] = useState(false);
  const [startDate, setStartDate] = useState(issue.start_date?.slice(0, 10) ?? "");
  const [dueDate, setDueDate] = useState(issue.due_date?.slice(0, 10) ?? "");
  const [estimateHours, setEstimateHours] = useState(issue.time_estimate_ms ? String(issue.time_estimate_ms / 3_600_000) : "");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const feature = issue.issue_type === "feature";
  const save = async () => {
    if (!onUpdate) return;
    if (startDate && dueDate && dueDate < startDate) { setError(t("schedule.invalid_range", "截止日期不能早于开始日期")); return; }
    setSaving(true); setError("");
    try {
      await onUpdate(issue.id, { start_date: startDate || null, due_date: dueDate || null, time_estimate_ms: Math.round(Number(estimateHours || 0) * 3_600_000) });
      setEditing(false);
    } catch { setError(t("common.error", "保存失败，请重试")); }
    finally { setSaving(false); }
  };
  const completed = issue.status === "closed" || issue.status === "resolved";
  const rowTone = completed ? "done" : risk.overdueDays > 0 ? "overdue" : risk.overEstimateMs > 0 ? "overrun" : issue.status === "in_progress" ? "active" : "pending";
  return <article className={`gantt-task-row rounded-2xl border border-[var(--border-light)] p-3.5 shadow-[var(--shadow-sm)] transition-shadow active:shadow-md gantt-task-row--${rowTone}`} aria-label={issue.title}>
    <div className="flex items-start justify-between gap-2"><Link to={`/issues/${issue.id}`} className="min-w-0 text-sm font-medium leading-5">{issue.title}</Link><span className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] ${feature ? "bg-violet-50 text-violet-700" : "bg-amber-50 text-amber-700"}`}>{t(feature ? "issues.type.feature" : "issues.type.bug", feature ? "需求" : "问题")}</span></div>
    <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-[var(--text-muted)]"><span className={`rounded-full px-2 py-1 text-[10px] font-medium ${issue.status === "in_progress" ? "bg-sky-50 text-sky-700" : terminalStatuses.has(issue.status) ? "bg-emerald-50 text-emerald-700" : "bg-[var(--bg-muted)] text-[var(--text-muted)]"}`}>{t(`issues.status.${issue.status}`, issue.status)}</span><span>{start === null && end === null ? t("schedule.unscheduled", "未排期") : `${dateLabel(start ?? end!, i18n?.resolvedLanguage || "zh-CN")}${start !== end ? ` – ${dateLabel(end ?? start!, i18n?.resolvedLanguage || "zh-CN")}` : ""}`}</span></div>
    <div className="mt-3 flex flex-wrap gap-1.5">{(issue.assignees ?? []).length === 0 ? <span className="rounded-full bg-[var(--bg-muted)] px-2 py-1 text-[10px] text-[var(--text-muted)]">{t("schedule.unassigned", "未分配")}</span> : issue.assignees!.map(person => <span key={person.id} className="rounded-full bg-indigo-50 px-2 py-1 text-[10px] text-indigo-700">{person.display_name || person.username} · {person.roles.map(role => t(`roles.${role}`, role)).join("/")}</span>)}{risk.overdueDays > 0 && <span className="rounded-full bg-rose-50 px-2 py-1 text-[10px] font-medium text-rose-700">{t("schedule.overdue_days", { count: risk.overdueDays, defaultValue: `逾期 ${risk.overdueDays} 天` })}</span>}{risk.overEstimateMs > 0 && <span className="rounded-full bg-orange-50 px-2 py-1 text-[10px] font-medium text-orange-700">{t("schedule.over_estimate", { hours: formatHours(risk.overEstimateMs), defaultValue: `超出 ${formatHours(risk.overEstimateMs)}` })}</span>}</div>
    <div className="mt-3 grid grid-cols-2 gap-2 rounded-xl bg-[var(--bg-muted)]/65 p-2.5 text-xs sm:grid-cols-3"><span className="text-[var(--text-muted)]">{t("schedule.estimate_short", "预估")} <strong className="ml-1 font-semibold text-[var(--text)]">{issue.time_estimate_ms ? formatHours(issue.time_estimate_ms) : t("schedule.not_estimated", "未预估")}</strong></span><span className="text-[var(--text-muted)]">{t("schedule.actual_short", "已用")} <strong className="ml-1 font-semibold text-[var(--text)]">{formatHours(issue.actual_time_ms ?? 0)}</strong></span>{(issue.time_estimate_ms ?? 0) > 0 && <span className="text-[var(--text-muted)]">{t("schedule.remaining_short", "剩余")} <strong className="ml-1 font-semibold text-[var(--text)]">{formatHours(Math.max(0, (issue.time_estimate_ms ?? 0) - (issue.actual_time_ms ?? 0)))}</strong></span>}</div>
    <div className="mt-3 grid grid-cols-2 gap-2">{canMove && <><button type="button" disabled={atTop} onClick={() => void onReorder?.(milestone.id, issue.id, "up")} className="btn btn-outline min-h-11 text-xs">{t("schedule.move_up", "提前一位")}</button><button type="button" disabled={atBottom} onClick={() => void onReorder?.(milestone.id, issue.id, "down")} className="btn btn-outline min-h-11 text-xs">{t("schedule.defer", "延一位")}</button></>}{canEdit && !terminalStatuses.has(issue.status) && issue.status !== "in_progress" && <button type="button" aria-label={t("schedule.start_insert", "插队并开始")} onClick={() => void onStart?.(milestone.id, issue)} className="btn btn-primary min-h-11 text-xs"><Play size={14}/>{t("schedule.quick_start", "开始并置顶")}</button>}{canEdit && onUpdate && <button type="button" onClick={() => setEditing(value => !value)} className="btn btn-outline min-h-11 text-xs"><Pencil size={14}/>{editing ? t("common.cancel", "取消") : t("schedule.edit", "设置排期")}</button>}{canEdit && <Link to={`/issues/${issue.id}/edit`} className="btn btn-outline min-h-11 col-span-2 text-xs"><UserRoundPen size={14}/>{t("schedule.manage_people", "管理负责人")}</Link>}</div>
    {editing && <div className="mt-3 grid grid-cols-2 gap-2 rounded-xl border border-blue-100 bg-white p-3 shadow-sm"><label className="field"><span className="field-label">{t("schedule.start_date", "开始日期")}</span><input type="date" value={startDate} onChange={event => setStartDate(event.target.value)} className="input"/></label><label className="field"><span className="field-label">{t("schedule.duration_days", "排期天数")}</span><input type="number" min="1" step="1" value={startDate && dueDate ? Math.max(1, Math.round((Date.parse(`${dueDate}T00:00:00`) - Date.parse(`${startDate}T00:00:00`)) / dayMs) + 1) : ""} onChange={event => { const days = Math.max(1, Number(event.target.value) || 1); if (startDate) { const endDate = new Date(Date.parse(`${startDate}T00:00:00`) + (days - 1) * dayMs); setDueDate(`${endDate.getFullYear()}-${String(endDate.getMonth() + 1).padStart(2, "0")}-${String(endDate.getDate()).padStart(2, "0")}`); } }} className="input"/></label><label className="field col-span-2"><span className="field-label">{t("schedule.estimate_hours", "预计工时（小时）")}</span><input type="number" min="0" step="0.25" value={estimateHours} onChange={event => setEstimateHours(event.target.value)} className="input"/></label>{error && <p role="alert" className="col-span-2 text-xs text-red-600">{error}</p>}<button type="button" onClick={() => setEditing(false)} className="btn btn-outline min-h-10">{t("common.cancel", "取消")}</button><button type="button" disabled={saving} onClick={() => void save()} className="btn btn-primary min-h-10"><Save size={14}/>{t("schedule.save", "保存排期")}</button></div>}
  </article>;
}

function TimelineBar({ start, end, left, width, className, itemId }: { start: number | null; end: number | null; left: (value: number) => string; width: (from: number, to: number) => string; className: string; itemId?: string }) {
  const { t } = useTranslation();
  if (start === null || end === null) return <span className="relative h-6 rounded bg-[var(--bg-muted)]" aria-label={t("schedule.unscheduled", "未排期")} />;
  const from = Math.min(start, end);
  const to = Math.max(start, end);
  return <div className="relative h-6 overflow-hidden rounded bg-[var(--bg-muted)]"><span data-testid={itemId ? `issue-bar-${itemId}` : undefined} className={`absolute top-1 h-4 rounded-full ${className}`} style={{ left: left(from), width: width(from, to + dayMs) }} /></div>;
}
