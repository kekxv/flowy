import { useEffect, useState } from "react";
import { useNavigate, useLocation, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { getIssue, updateIssue } from "../api/issues";
import { STAT, PRIS } from "../constants";
import { Skeleton } from "../components/ui/Skeleton";
import MarkdownEditor from "../components/MarkdownEditor";

export default function IssueEditPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate(); const location = useLocation(); const { t } = useTranslation();
  const returnTo = typeof location.state?.from === "string" && (location.state.from === "/issues" || location.state.from.startsWith("/issues?")) ? location.state.from : "/issues";
  const [title, setTitle] = useState(""); const [desc, setDesc] = useState("");
  const [status, setStatus] = useState(""); const [priority, setPriority] = useState("");
  const [startDate, setStartDate] = useState(""); const [dueDate, setDueDate] = useState("");
  const [estimateHours, setEstimateHours] = useState("");
  const [scheduleError, setScheduleError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => { if(!id)return; getIssue(id).then(d=>{ setTitle(d.title); setDesc(d.description); setStatus(d.status); setPriority(d.priority); setEstimateHours(d.time_estimate_ms ? String(d.time_estimate_ms / 3600000) : ""); setStartDate(d.start_date || ""); setDueDate(d.due_date || ""); setLoading(false); }); }, [id]);

  const handle = async (e: React.FormEvent) => { e.preventDefault(); if(!id)return; if (startDate && dueDate && dueDate < startDate) { setScheduleError(t("schedule.invalid_range", "截止日期不能早于开始日期")); return; } setScheduleError(""); await updateIssue(id,{title,description:desc,status,priority,start_date:startDate || null,due_date:dueDate || null,time_estimate_ms:Math.round(Number(estimateHours) * 3600000)}); navigate(`/issues/${id}`, { state: { from: returnTo } }); };

  if (loading) return (
    <div className="panel mx-auto max-w-3xl space-y-3 p-5 page-enter">
      <Skeleton className="h-5 w-1/2" />
      <Skeleton className="h-9 w-full" />
      <Skeleton className="h-40 w-full" />
    </div>
  );

  return (
    <div className="mx-auto max-w-5xl space-y-6 page-enter">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-[var(--text)]">{t("issues.edit_issue")}</h1>
        <p className="mt-0.5 text-[13px] text-[var(--text-muted)] font-mono">#{id?.slice(0,8)}</p>
      </div>

      <form onSubmit={handle} className="card rounded-xl p-7 space-y-5">
        <div>
          <label className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1.5 block">{t("common.title")} *</label>
          <input required value={title} onChange={e => setTitle(e.target.value)} className="input text-sm"/>
        </div>

        <div>
          <label className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1.5 block">
            {t("common.description")} <span className="font-normal lowercase text-[var(--text-muted)]">(Markdown)</span>
          </label>
          <MarkdownEditor value={desc} onChange={setDesc} rows={14} className="min-h-[360px]" />
        </div>

        <div className="grid grid-cols-2 gap-4">
          <div>
            <label className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1.5 block">{t("common.status")}</label>
            <select value={status} onChange={e => setStatus(e.target.value)} className="input text-sm">
              {STAT.map(s => <option key={s} value={s}>{t(`issues.status.${s}`)}</option>)}
            </select>
          </div>
          <div>
            <label className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1.5 block">{t("common.priority")}</label>
            <select value={priority} onChange={e => setPriority(e.target.value)} className="input text-sm">
              {PRIS.map(p => <option key={p} value={p}>{t(`issues.priority.${p}`)}</option>)}
            </select>
          </div>
        </div>
        <div className="grid grid-cols-2 gap-4"><div><label className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1.5 block">Start date</label><input type="date" value={startDate} onChange={e=>setStartDate(e.target.value)} className="input text-sm"/></div><div><label className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1.5 block">{t("common.due_date", "Due date")}</label><input type="date" value={dueDate} onChange={e=>setDueDate(e.target.value)} className="input text-sm"/></div></div>

        <label className="field"><span className="field-label">{t("schedule.estimate_hours", "预估工时（小时）")}</span><input aria-label={t("schedule.estimate_hours", "预估工时（小时）")} type="number" min="0" step="0.25" value={estimateHours} onChange={e => setEstimateHours(e.target.value)} className="input text-sm" /><span className="text-xs text-[var(--text-muted)]">{t("schedule.estimate_hint", "留空表示暂未预估")}</span></label>
        {scheduleError && <p role="alert" className="text-sm text-red-600">{scheduleError}</p>}
        <div className="flex gap-3 pt-1">
          <button type="submit" className="btn btn-primary">{t("common.save")}</button>
          <button type="button" onClick={() => navigate(`/issues/${id}`, { state: { from: returnTo } })} className="btn btn-ghost">{t("common.cancel")}</button>
        </div>
      </form>
    </div>
  );
}
