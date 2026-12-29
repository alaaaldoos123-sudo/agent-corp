import { Fragment, useState, type ReactNode } from "react";
import { useI18n } from "../lib/i18n";

interface MarkdownViewProps {
  content: string;
  className?: string;
}

type Block =
  | { type: "heading"; level: number; text: string }
  | { type: "code"; lang: string; code: string }
  | { type: "ul"; items: string[] }
  | { type: "ol"; items: string[] }
  | { type: "quote"; lines: string[] }
  | { type: "hr" }
  | { type: "paragraph"; text: string };

function parseBlocks(markdown: string): Block[] {
  const lines = markdown.replace(/\r\n/g, "\n").split("\n");
  const blocks: Block[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Fenced code block
    const fenceMatch = /^```(\w*)\s*$/.exec(trimmed);
    if (fenceMatch) {
      const lang = fenceMatch[1] || "";
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1; // consume closing fence
      blocks.push({ type: "code", lang, code: codeLines.join("\n") });
      continue;
    }

    // Horizontal rule
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push({ type: "hr" });
      i += 1;
      continue;
    }

    // Heading (#..###)
    const headingMatch = /^(#{1,3})\s+(.+)$/.exec(trimmed);
    if (headingMatch) {
      blocks.push({
        type: "heading",
        level: headingMatch[1].length,
        text: headingMatch[2].trim(),
      });
      i += 1;
      continue;
    }

    // Blockquote
    if (trimmed.startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i += 1;
      }
      blocks.push({ type: "quote", lines: quoteLines });
      continue;
    }

    // Unordered list
    if (/^[-*+]\s+/.test(trimmed)) {
      const items: string[] = [];
      while (i < lines.length && /^[-*+]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^[-*+]\s+/, ""));
        i += 1;
      }
      blocks.push({ type: "ul", items });
      continue;
    }

    // Ordered list
    if (/^\d+[.)]\s+/.test(trimmed)) {
      const items: string[] = [];
      while (i < lines.length && /^\d+[.)]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^\d+[.)]\s+/, ""));
        i += 1;
      }
      blocks.push({ type: "ol", items });
      continue;
    }

    // Paragraph (gather consecutive plain lines)
    const paraLines: string[] = [trimmed];
    i += 1;
    while (i < lines.length) {
      const nextTrimmed = lines[i].trim();
      if (
        !nextTrimmed ||
        nextTrimmed.startsWith("```") ||
        /^#{1,3}\s+/.test(nextTrimmed) ||
        /^[-*+]\s+/.test(nextTrimmed) ||
        /^\d+[.)]\s+/.test(nextTrimmed) ||
        nextTrimmed.startsWith(">") ||
        /^(-{3,}|\*{3,}|_{3,})$/.test(nextTrimmed)
      ) {
        break;
      }
      paraLines.push(nextTrimmed);
      i += 1;
    }
    blocks.push({ type: "paragraph", text: paraLines.join(" ") });
  }

  return blocks;
}

const INLINE_RE = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)/g;

function renderInline(text: string): ReactNode[] {
  const parts = text.split(INLINE_RE);
  return parts.map((part, idx) => {
    if (!part) return null;
    if (part.startsWith("`") && part.endsWith("`") && part.length >= 2) {
      return (
        <code
          key={idx}
          dir="ltr"
          className="rounded bg-slate-800/90 px-1.5 py-0.5 font-mono text-[12px] text-indigo-200"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.startsWith("**") && part.endsWith("**") && part.length >= 4) {
      return (
        <strong key={idx} className="font-semibold text-white">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("*") && part.endsWith("*") && part.length >= 3) {
      return (
        <em key={idx} className="italic text-slate-200">
          {part.slice(1, -1)}
        </em>
      );
    }
    return <Fragment key={idx}>{part}</Fragment>;
  });
}

function CodeBlock({ lang, code }: { lang: string; code: string }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // clipboard unavailable
    }
  };

  return (
    <div
      dir="ltr"
      className="my-2 overflow-hidden rounded-xl border border-slate-800 bg-slate-950"
    >
      <div className="flex items-center justify-between border-b border-slate-800/80 bg-slate-900/70 px-3 py-1.5 text-[10px]">
        <span className="font-mono uppercase tracking-wider text-slate-400">
          {lang || "text"}
        </span>
        <button
          type="button"
          onClick={() => void handleCopy()}
          className="rounded bg-slate-800 px-2 py-0.5 font-medium text-slate-200 transition hover:bg-slate-700"
        >
          {copied ? t("office.copied") : t("office.copy")}
        </button>
      </div>
      <pre className="max-h-96 overflow-auto p-3 font-mono text-[12px] leading-relaxed text-slate-200">
        <code>{code}</code>
      </pre>
    </div>
  );
}

/** XSS-safe, zero-dependency Markdown renderer with automatic RTL/LTR block direction. */
export default function MarkdownView({ content, className = "" }: MarkdownViewProps) {
  const blocks = parseBlocks(content);
  return (
    <div className={`space-y-2.5 text-sm leading-relaxed text-slate-100 ${className}`}>
      {blocks.map((block, idx) => {
        if (block.type === "code") {
          return <CodeBlock key={idx} lang={block.lang} code={block.code} />;
        }
        if (block.type === "hr") {
          return <hr key={idx} className="my-3 border-slate-800" />;
        }
        if (block.type === "heading") {
          if (block.level === 1) {
            return (
              <h3
                key={idx}
                dir="auto"
                className="pt-1 text-base font-bold text-white"
              >
                {renderInline(block.text)}
              </h3>
            );
          }
          if (block.level === 2) {
            return (
              <h4
                key={idx}
                dir="auto"
                className="pt-1 text-sm font-semibold text-indigo-200"
              >
                {renderInline(block.text)}
              </h4>
            );
          }
          return (
            <h5
              key={idx}
              dir="auto"
              className="text-xs font-semibold uppercase tracking-wide text-slate-300"
            >
              {renderInline(block.text)}
            </h5>
          );
        }
        if (block.type === "quote") {
          return (
            <blockquote
              key={idx}
              dir="auto"
              className="border-s-2 border-indigo-500/60 bg-slate-900/50 px-3 py-1.5 text-xs text-slate-300"
            >
              {block.lines.map((line, lIdx) => (
                <p key={lIdx}>{renderInline(line)}</p>
              ))}
            </blockquote>
          );
        }
        if (block.type === "ul") {
          return (
            <ul key={idx} className="list-disc space-y-1 ps-5">
              {block.items.map((item, itemIdx) => (
                <li key={itemIdx} dir="auto">
                  {renderInline(item)}
                </li>
              ))}
            </ul>
          );
        }
        if (block.type === "ol") {
          return (
            <ol key={idx} className="list-decimal space-y-1 ps-5">
              {block.items.map((item, itemIdx) => (
                <li key={itemIdx} dir="auto">
                  {renderInline(item)}
                </li>
              ))}
            </ol>
          );
        }
        return (
          <p key={idx} dir="auto">
            {renderInline(block.text)}
          </p>
        );
      })}
    </div>
  );
}
