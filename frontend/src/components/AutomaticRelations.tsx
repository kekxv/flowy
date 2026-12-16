import { useEffect, useState } from "react";
import { BookOpen, FileText, RefreshCw, Sparkles } from "lucide-react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import api from "../api/client";
import type { IssueRecommendation, WikiRecommendation } from "../api/wiki";

interface Recommendations {
  wiki: WikiRecommendation[];
  issues?: IssueRecommendation[];
}

export default function AutomaticRelations({ source, sourceId, revision }: {
  source: "wiki" | "issues";
  sourceId: string;
  revision?: string;
}) {
  const { t } = useTranslation();
  const [result, setResult] = useState<Recommendations | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let alive = true;
    setResult(null);
    setFailed(false);
    api.get<Recommendations>(`/${source}/${sourceId}/recommendations`).then(response => {
      if (alive) setResult(response.data);
    }).catch(() => { if (alive) setFailed(true); });
    return () => { alive = false; };
  }, [source, sourceId, revision, attempt]);

  const wiki = (result?.wiki ?? []).filter(page => page.score > 50);
  const issues = (result?.issues ?? []).filter(issue => issue.score > 50);
  return (
    <section className="panel overflow-hidden" aria-label={t("recommendations.title")}>
      <div className="panel-head">
        <h2 className="panel-title"><Sparkles size={13} />{t("recommendations.title")}</h2>
        <span className="text-[10px] text-[var(--text-faint)]">{t("recommendations.hint")}</span>
      </div>
      {failed ? (
        <div className="flex items-center justify-between gap-3 px-4 py-3 text-[12px] text-[var(--text-muted)]">
          <span>{t("recommendations.error")}</span>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setAttempt(value => value + 1)}><RefreshCw size={12} />{t("recommendations.retry")}</button>
        </div>
      ) : !result ? (
        <p role="status" className="px-4 py-3 text-[12px] text-[var(--text-muted)]">{t("recommendations.loading")}</p>
      ) : (
        <div className={source === "wiki" ? "grid divide-y divide-[var(--border-light)] lg:grid-cols-2 lg:divide-x lg:divide-y-0" : ""}>
          <div className="min-w-0 p-4">
            <h3 className="mb-2 flex items-center gap-1.5 text-[12px] font-semibold text-[var(--text-secondary)]"><BookOpen size={13} />{t("recommendations.wiki")}</h3>
            {wiki.length === 0 && <p className="text-[12px] text-[var(--text-faint)]">{t("recommendations.empty_wiki")}</p>}
            <ul className="space-y-1">{wiki.map(page => (
              <li key={page.id}><Link to={`/wiki/${page.id}`} className="block rounded-lg p-2 hover:bg-[var(--bg-hover)]">
                <span className="block break-words text-[12.5px] text-[var(--primary)]">{page.title}</span>
                <span className="mt-1 flex flex-wrap justify-between gap-1 text-[10.5px] text-[var(--text-faint)]"><span>{page.matched_terms.join(" · ")}</span><span>{t("recommendations.score", { score: page.score })}</span></span>
              </Link></li>
            ))}</ul>
          </div>
          {source === "wiki" && <div className="min-w-0 p-4">
            <h3 className="mb-2 flex items-center gap-1.5 text-[12px] font-semibold text-[var(--text-secondary)]"><FileText size={13} />{t("recommendations.issues")}</h3>
            {issues.length === 0 && <p className="text-[12px] text-[var(--text-faint)]">{t("recommendations.empty_issues")}</p>}
            <ul className="space-y-1">{issues.map(issue => (
              <li key={issue.id}><Link to={`/issues/${issue.id}`} className="block rounded-lg p-2 hover:bg-[var(--bg-hover)]">
                <span className="mb-1 inline-block rounded bg-[var(--bg-muted)] px-1.5 py-0.5 text-[10px] text-[var(--text-muted)]">{t(issue.issue_type === "feature" ? "recommendations.feature" : "recommendations.bug")} · {t(`issues.status.${issue.status}`)}</span>
                <span className="block break-words text-[12.5px] text-[var(--primary)]">{issue.title}</span>
                <span className="mt-1 flex flex-wrap justify-between gap-1 text-[10.5px] text-[var(--text-faint)]"><span>{issue.matched_terms.join(" · ")}</span><span>{t("recommendations.score", { score: issue.score })}</span></span>
              </Link></li>
            ))}</ul>
          </div>}
        </div>
      )}
    </section>
  );
}
