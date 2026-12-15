import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowDown, ArrowUp, Pencil, Pin, Save, X } from "lucide-react";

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
}

export interface GanttMilestone {
  id: string;
  name: string;
  start_date?: string | null;
  due_date?: string | null;
  progress?: number;
  issues: GanttItem[];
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

function asDay(value: string | Date): number {
  if (value instanceof Date) return new Date(value.getFullYear(), value.getMonth(), value.getDate()).getTime();
  return dateValue(value) ?? dateValue(new Date().toISOString().slice(0, 10))!;
}

export function getScheduleRisk(item: GanttItem, today: string | Date = new Date()): { overdueDays: number; overEstimateMs: number } {
  if (terminalStatuses.has(item.status)) return { overdueDays: 0, overEstimateMs: 0 };
  const due = dateValue(item.due_date);
  const todayValue = asDay(today);
  return {
    overdueDays: due !== null && due < todayValue ? Math.floor((todayValue - due) / dayMs) : 0,
    overEstimateMs: (item.time_estimate_ms ?? 0) > 0
      ? Math.max(0, (item.actual_time_ms ?? 0) - (item.time_estimate_ms ?? 0))
      : 0,
  };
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
}: {
  milestones: GanttMilestone[];
  onReorder?: (milestoneId: string, issueId: string, direction: Direction) => void | Promise<void>;
  onUpdate?: (issueId: string, patch: IssuePatch) => void | Promise<void>;
}) {
  const { t, i18n } = useTranslation();
  const [rangeMode, setRangeMode] = useState<"month" | "quarter" | "all">("month");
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
    <div className="gantt-card overflow-x-auto rounded-2xl border border-[var(--border)] bg-white p-4 shadow-[var(--shadow-sm)]">
      <div className="min-w-[920px]">
        <div className="mb-3 flex justify-end gap-1" role="group" aria-label={t("milestones.time_range", "时间范围")}>
          {(["month", "quarter", "all"] as const).map((mode) => <button key={mode} type="button" aria-pressed={rangeMode === mode} onClick={() => setRangeMode(mode)} className={`rounded-md px-2 py-1 text-[10px] ${rangeMode === mode ? "bg-[var(--primary-subtle)] font-semibold text-[var(--primary)]" : "text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"}`}>{t(`schedule.range.${mode}`, mode === "month" ? "本月" : mode === "quarter" ? "本季度" : "全范围")}</button>)}
        </div>
        <div className="mb-3 grid grid-cols-[300px_1fr] border-b border-[var(--border-light)] pb-2">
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
          return (
            <section key={milestone.id} className="relative border-b border-[var(--border-light)] py-3 last:border-0" aria-label={milestone.name}>
              <div className="pointer-events-none absolute bottom-0 left-[300px] right-0 top-0 z-0" aria-label={t("milestones.today", "今天")}><div className="absolute bottom-0 top-0 border-l border-dashed border-sky-400/60" style={{ left: todayX }} /></div>
              <div className="relative z-[1] grid grid-cols-[300px_1fr] items-center gap-3">
                <Link to={`/milestones/${milestone.id}`} className="truncate text-[13px] font-semibold text-[var(--text)] hover:text-[var(--primary)]">{milestone.name}<span className="ml-2 text-[10px] font-normal text-[var(--text-faint)]">{milestone.progress ?? 0}%</span></Link>
                <TimelineBar start={milestoneStart} end={milestoneEnd} left={left} width={width} className="bg-[var(--primary)]/20" />
              </div>
              {orderedIssues.map((issue) => {
                const orderIndex = active.findIndex((candidate) => candidate.id === issue.id);
                const isTerminal = terminalStatuses.has(issue.status);
                const risk = getScheduleRisk(issue, today);
                const issueStart = dateValue(issue.start_date) ?? dateValue(issue.due_date);
                const issueEnd = dateValue(issue.due_date) ?? issueStart;
                return <IssueRow key={issue.id} milestone={milestone} issue={issue} issueStart={issueStart} issueEnd={issueEnd} risk={risk} left={left} width={width} canMove={!isTerminal && !!issue.can_edit} canEdit={!!issue.can_edit} atTop={orderIndex <= 0} atBottom={orderIndex === active.length - 1} onReorder={onReorder} onUpdate={onUpdate} />;
              })}
            </section>
          );
        })}
      </div>
    </div>
  );
}

function IssueRow({ milestone, issue, issueStart, issueEnd, risk, left, width, canMove, canEdit, atTop, atBottom, onReorder, onUpdate }: {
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
}) {
  const { t, i18n } = useTranslation();
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [startDate, setStartDate] = useState(issue.start_date?.slice(0, 10) ?? "");
  const [dueDate, setDueDate] = useState(issue.due_date?.slice(0, 10) ?? "");
  const [estimateHours, setEstimateHours] = useState(issue.time_estimate_ms ? String(issue.time_estimate_ms / 3_600_000) : "");
  const [error, setError] = useState("");
  const isFeature = issue.issue_type === "feature";
  const actualMs = issue.actual_time_ms ?? 0;
  const estimateMs = issue.time_estimate_ms ?? 0;
  const remainingMs = Math.max(0, estimateMs - actualMs);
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
    <div className="relative z-[1] mt-2 grid grid-cols-[300px_1fr] items-center gap-3">
      <div className="min-w-0 pl-3">
        <div className="flex min-w-0 items-center gap-1.5">
          <span className={`shrink-0 rounded px-1 py-0.5 text-[9px] font-semibold ${isFeature ? "bg-violet-50 text-violet-600" : "bg-amber-50 text-amber-700"}`}>{t(isFeature ? "issues.type.feature" : "issues.type.bug", isFeature ? "需求" : "问题")}</span>
          <Link to={`/issues/${issue.id}`} className="truncate text-[12px] text-[var(--text-muted)] hover:text-[var(--primary)]">{issue.title}</Link>
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[10px] text-[var(--text-faint)]">
          <span>{t(`issues.priority.${issue.priority ?? "medium"}`, issue.priority ?? "medium")}</span><span>·</span>
          <span>{t(`issues.status.${issue.status}`, issue.status)}</span>
          {issueStart === null && issueEnd === null ? <span className="rounded bg-slate-100 px-1 text-slate-600">{t("schedule.unscheduled", "未排期")}</span> : <span>{plannedStart}{plannedStart !== plannedEnd ? ` – ${plannedEnd}` : ""}</span>}
          <span>·</span><span>{t("schedule.estimate_short", "预估")} {estimateMs > 0 ? formatHours(estimateMs) : t("schedule.not_estimated", "未预估")}</span><span>{t("schedule.actual_short", "已用")} {formatHours(actualMs)}</span>{estimateMs > 0 && <span>{t("schedule.remaining_short", "剩余")} {formatHours(remainingMs)}</span>}
          {risk.overdueDays > 0 && <span role="status" className="rounded bg-red-50 px-1 text-red-700">{t("schedule.overdue_days", { count: risk.overdueDays, defaultValue: `逾期 ${risk.overdueDays} 天` })}</span>}
          {risk.overEstimateMs > 0 && <span role="status" className="rounded bg-orange-50 px-1 text-orange-700">{t("schedule.over_estimate", { hours: formatHours(risk.overEstimateMs), defaultValue: `超出 ${formatHours(risk.overEstimateMs)}` })}</span>}
        </div>
        {canMove && <div className="mt-1 flex items-center gap-1">
          <button type="button" disabled={atTop} aria-label={t("schedule.move_up", "上移")} onClick={() => void onReorder?.(milestone.id, issue.id, "up")} className="rounded p-0.5 text-[var(--text-faint)] hover:bg-[var(--bg-muted)] disabled:opacity-35"><ArrowUp size={12}/></button>
          <button type="button" disabled={atBottom} aria-label={t("schedule.move_down", "下移")} onClick={() => void onReorder?.(milestone.id, issue.id, "down")} className="rounded p-0.5 text-[var(--text-faint)] hover:bg-[var(--bg-muted)] disabled:opacity-35"><ArrowDown size={12}/></button>
          <button type="button" disabled={atTop} aria-label={t("schedule.move_top", "移到队首")} onClick={() => void onReorder?.(milestone.id, issue.id, "top")} className="rounded p-0.5 text-[var(--text-faint)] hover:bg-[var(--bg-muted)] disabled:opacity-35"><Pin size={12}/></button>
          {canEdit && onUpdate && <button type="button" aria-label={t("schedule.edit", "编辑排期")} onClick={() => setEditing(!editing)} className="rounded p-0.5 text-[var(--text-faint)] hover:bg-[var(--bg-muted)]">{editing ? <X size={12}/> : <Pencil size={12}/>}</button>}
        </div>}
        {canEdit && !canMove && onUpdate && <button type="button" aria-label={t("schedule.edit", "编辑排期")} onClick={() => setEditing(!editing)} className="mt-1 rounded p-0.5 text-[var(--text-faint)] hover:bg-[var(--bg-muted)]">{editing ? <X size={12}/> : <Pencil size={12}/>}</button>}
        {editing && <div className="mt-2 space-y-1 rounded-lg border border-[var(--border-light)] bg-white p-2">
          <label className="block text-[10px] text-[var(--text-muted)]">{t("schedule.start_date", "开始日期")}<input aria-label={t("schedule.start_date", "开始日期")} type="date" value={startDate} onChange={(event) => setStartDate(event.target.value)} className="input mt-0.5 h-7 text-xs" /></label>
          <label className="block text-[10px] text-[var(--text-muted)]">{t("schedule.due_date", "截止日期")}<input aria-label={t("schedule.due_date", "截止日期")} type="date" value={dueDate} onChange={(event) => setDueDate(event.target.value)} className="input mt-0.5 h-7 text-xs" /></label>
          <label className="block text-[10px] text-[var(--text-muted)]">{t("schedule.estimate_hours", "预估工时（小时）")}<input aria-label={t("schedule.estimate_hours", "预估工时（小时）")} type="number" min="0" step="0.25" value={estimateHours} onChange={(event) => setEstimateHours(event.target.value)} className="input mt-0.5 h-7 text-xs" /></label>
          {error && <p role="alert" className="text-[10px] text-red-600">{error}</p>}
          <button type="button" disabled={saving} onClick={() => void save()} className="btn btn-primary btn-sm h-7"><Save size={11}/>{t("schedule.save", "保存排期")}</button>
        </div>}
      </div>
      <TimelineBar start={issueStart} end={issueEnd} left={left} width={width} className={terminalStatuses.has(issue.status) ? "bg-emerald-500" : risk.overdueDays > 0 ? "bg-red-500" : risk.overEstimateMs > 0 ? "bg-orange-500" : "bg-[var(--primary)]"} itemId={issue.id} />
    </div>
  );
}

function TimelineBar({ start, end, left, width, className, itemId }: { start: number | null; end: number | null; left: (value: number) => string; width: (from: number, to: number) => string; className: string; itemId?: string }) {
  const { t } = useTranslation();
  if (start === null || end === null) return <span className="relative h-6 rounded bg-[var(--bg-muted)]" aria-label={t("schedule.unscheduled", "未排期")} />;
  const from = Math.min(start, end);
  const to = Math.max(start, end);
  return <div className="relative h-6 overflow-hidden rounded bg-[var(--bg-muted)]"><span data-testid={itemId ? `issue-bar-${itemId}` : undefined} className={`absolute top-1 h-4 rounded-full ${className}`} style={{ left: left(from), width: width(from, to + dayMs) }} /></div>;
}
