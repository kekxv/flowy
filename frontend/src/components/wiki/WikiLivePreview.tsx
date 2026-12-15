import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { createPortal } from "react-dom";
import { Smartphone, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import ImagePreviewMarkdown from "../ImagePreviewMarkdown";

interface WikiLivePreviewProps {
  title: string;
  summary: string;
  content: string;
  onClose: () => void;
}

export default function WikiLivePreview({ title, summary, content, onClose }: WikiLivePreviewProps) {
  const { t } = useTranslation();
  const panelRef = useRef<HTMLElement>(null);
  const dragRef = useRef<{ offsetX: number; offsetY: number; pointerId: number } | null>(null);
  const [position, setPosition] = useState<{ x: number; y: number } | null>(null);
  const [floating, setFloating] = useState(() => window.innerWidth >= 1100);

  useEffect(() => {
    const updateLayout = () => {
      const desktop = window.innerWidth >= 1100;
      setFloating(desktop);
      if (!desktop) {
        dragRef.current = null;
        setPosition(null);
      }
    };
    window.addEventListener("resize", updateLayout);
    return () => window.removeEventListener("resize", updateLayout);
  }, []);

  const startDrag = (event: ReactPointerEvent<HTMLElement>) => {
    if (!floating) return;
    if ((event.target as HTMLElement).closest("button")) return;
    const panel = panelRef.current;
    if (!panel) return;
    const rect = panel.getBoundingClientRect();
    dragRef.current = { offsetX: event.clientX - rect.left, offsetY: event.clientY - rect.top, pointerId: event.pointerId };
    setPosition({ x: rect.left, y: rect.top });
    try { event.currentTarget.setPointerCapture?.(event.pointerId); } catch { /* Pointer capture is unavailable in some embedded browsers. */ }
  };

  const moveDrag = (event: ReactPointerEvent<HTMLElement>) => {
    const drag = dragRef.current;
    const panel = panelRef.current;
    if (!drag || drag.pointerId !== event.pointerId || !panel) return;
    setPosition({
      x: Math.max(0, Math.min(window.innerWidth - panel.offsetWidth, event.clientX - drag.offsetX)),
      y: Math.max(0, Math.min(window.innerHeight - panel.offsetHeight, event.clientY - drag.offsetY)),
    });
  };

  const hasManualPosition = position !== null;
  useEffect(() => {
    if (!hasManualPosition) return;
    const keepInViewport = () => {
      const panel = panelRef.current;
      if (!panel) return;
      setPosition(current => current && ({
        x: Math.max(0, Math.min(window.innerWidth - panel.offsetWidth, current.x)),
        y: Math.max(0, Math.min(window.innerHeight - panel.offsetHeight, current.y)),
      }));
    };
    window.addEventListener("resize", keepInViewport);
    return () => window.removeEventListener("resize", keepInViewport);
  }, [hasManualPosition]);

  const panel = (
    <aside ref={panelRef} style={position ? { left: position.x, top: position.y, right: "auto", transform: "none" } : undefined} className="wiki-live-preview" aria-label={t("wiki.live_preview_title", "手机页面实时预览")}>
      <header
        className="wiki-live-preview-header"
        title={t("wiki.drag_preview", "拖动标题栏移动预览")}
        onPointerDown={startDrag}
        onPointerMove={moveDrag}
        onPointerUp={() => { dragRef.current = null; }}
        onPointerCancel={() => { dragRef.current = null; }}
      >
        <span><Smartphone size={14} />{t("wiki.live_preview_title", "手机页面实时预览")}</span>
        <button type="button" onClick={onClose} aria-label={t("common.close", "关闭")}>
          <X size={16} />
        </button>
      </header>
      <div className="wiki-phone-frame">
        <div className="wiki-phone-notch" aria-hidden="true" />
        <div className="wiki-phone-screen">
          <div className="wiki-phone-status"><span>9:41</span><span>●●● ▰</span></div>
          <div className="wiki-phone-brand">FLOWY <span>{t("wiki.title", "知识库")}</span></div>
          <article className="wiki-phone-content">
            <h1>{title.trim() || t("wiki.page_title_placeholder", "页面标题")}</h1>
            {summary.trim() && <div className="wiki-phone-summary prose prose-sm max-w-none text-[12px] leading-relaxed text-[var(--text-secondary)]"><ImagePreviewMarkdown>{summary}</ImagePreviewMarkdown></div>}
            <div className="wiki-phone-markdown prose prose-sm max-w-none text-[13px] leading-relaxed text-[var(--text-secondary)]">
              {content.trim()
                ? <ImagePreviewMarkdown>{content}</ImagePreviewMarkdown>
                : <p className="wiki-phone-empty">{t("wiki.no_content_preview", "暂无正文")}</p>}
            </div>
          </article>
        </div>
      </div>
    </aside>
  );

  // Fixed coordinates must be relative to the viewport, including while an
  // ancestor is transformed by the page entrance animation.
  return floating ? createPortal(panel, document.body) : panel;
}
