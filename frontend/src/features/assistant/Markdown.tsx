import { useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { HBarList, type BarRow } from "../../components/viz";

/**
 * Model output as Markdown (tables, lists, bold). Raw HTML in the answer is never rendered (skipHtml), and links open
 * in a new tab without passing the portal as referrer. A table with a name column and a number column can be shown
 * as a bar chart (Table / Chart switch); the numbers are the answer's own, nothing is computed here.
 */
export function Markdown({ text }: { text: string }) {
  return (
    <div className="ai-md">
      <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml
        components={{
          a: ({ href, children }) => <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>,
          table: ({ node, children }) => <AnswerTable node={node as HastNode | undefined}>{children}</AnswerTable>,
        }}>
        {text}
      </ReactMarkdown>
    </div>
  );
}

interface HastNode { type: string; tagName?: string; value?: string; children?: HastNode[] }

function textOf(n: HastNode): string {
  if (n.type === "text") return n.value ?? "";
  return (n.children ?? []).map(textOf).join("");
}

function rowsOf(table: HastNode): string[][] {
  const out: string[][] = [];
  const walk = (n: HastNode) => {
    if (n.tagName === "tr") out.push((n.children ?? []).filter((c) => c.tagName === "td" || c.tagName === "th").map((c) => textOf(c).trim()));
    else (n.children ?? []).forEach(walk);
  };
  walk(table);
  return out;
}

export function toNumber(cell: string): number | null {
  const t = cell.replace(/[,\s]/g, "").replace(/^₹/, "").replace(/%$/, "");
  return /^-?\d+(\.\d+)?$/.test(t) ? Number(t) : null;
}

/** The first column of names and the right-most column that is numeric in every body row, if there is one. */
export function chartable(rows: string[][]): { label: string; unit: string; bars: BarRow[] } | null {
  const [head, ...body] = rows;
  if (!head || body.length < 2 || body.length > 60 || head.length < 2) return null;
  for (let c = head.length - 1; c >= 1; c--) {
    const values = body.map((r) => toNumber(r[c] ?? ""));
    if (values.every((v) => v !== null) && values.some((v) => v !== 0)) {
      const unit = body.some((r) => (r[c] ?? "").trim().endsWith("%")) ? "%" : "";
      return {
        label: `${head[c]} by ${head[0]}`, unit,
        bars: body.filter((r) => !/^(total|grand total)$/i.test(r[0] ?? ""))
          .map((r, i) => ({ label: r[0] || `Row ${i + 1}`, value: values[body.indexOf(r)] as number, display: r[c] })),
      };
    }
  }
  return null;
}

function AnswerTable({ node, children }: { node?: HastNode; children: ReactNode }) {
  const [view, setView] = useState<"table" | "chart">("table");
  const chart = node ? chartable(rowsOf(node)) : null;
  return (
    <div className="ai-table-block">
      {chart && (
        <div className="ai-view-switch" role="group" aria-label="Show as">
          <button type="button" aria-pressed={view === "table"} onClick={() => setView("table")}>Table</button>
          <button type="button" aria-pressed={view === "chart"} onClick={() => setView("chart")}>Chart</button>
        </div>
      )}
      {view === "chart" && chart
        ? <div className="ai-chart"><HBarList rows={chart.bars} label={chart.label} unit={chart.unit} limit={15} /></div>
        : <div className="ai-table-wrap"><table>{children}</table></div>}
    </div>
  );
}
