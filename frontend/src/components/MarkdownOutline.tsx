import type { ReactNode } from "react";
import type { Components } from "react-markdown";

export interface OutlineItem {
  id: string;
  text: string;
  level: number;
  line: number;
}

/** Headings (h1–h3) outside code fences, with ids used by both TOC and anchors. */
export function buildMarkdownOutline(markdown: string): OutlineItem[] {
  const items: OutlineItem[] = [];
  let inFence = false;
  markdown.split("\n").forEach((rawLine, index) => {
    const line = rawLine.trimEnd();
    if (/^\s*(```|~~~)/.test(line)) {
      inFence = !inFence;
      return;
    }
    if (inFence) return;
    const match = /^(#{1,3})\s+(.+?)\s*#*$/.exec(line);
    if (!match) return;
    const raw = match[2] ?? "";
    const text = raw
      .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
      .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
      .replace(/[*_`~]/g, "")
      .trim();
    if (!text) return;
    items.push({ id: `wiki-heading-${index + 1}`, text, level: (match[1] ?? "#").length, line: index + 1 });
  });
  return items;
}

/** ReactMarkdown heading renderers that attach the outline ids by source line. */
export function buildHeadingComponents(outline: OutlineItem[]): Pick<Components, "h1" | "h2" | "h3"> {
  const idByLine = new Map(outline.map(item => [item.line, item.id]));
  const makeHeading = (Tag: "h1" | "h2" | "h3") =>
    function Heading({ node, children }: { node?: { position?: { start?: { line?: number } } }; children?: ReactNode }) {
      const line = node?.position?.start?.line;
      return <Tag id={line ? idByLine.get(line) : undefined}>{children}</Tag>;
    };
  return { h1: makeHeading("h1"), h2: makeHeading("h2"), h3: makeHeading("h3") };
}
