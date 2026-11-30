import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

/**
 * Model output as Markdown (tables, lists, bold). Raw HTML in the answer is never rendered (skipHtml), and links open
 * in a new tab without passing the portal as referrer.
 */
export function Markdown({ text }: { text: string }) {
  return (
    <div className="ai-md">
      <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml
        components={{
          a: ({ href, children }) => <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>,
          table: ({ children }) => <div className="ai-table-wrap"><table>{children}</table></div>,
        }}>
        {text}
      </ReactMarkdown>
    </div>
  );
}
