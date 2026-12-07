import type { Highlight } from "../api/types";

export function HighlightList({ items }: { items: Highlight[] }) {
  return (
    <ul className="hl-list">
      {items.map((h, i) => <li key={i} className={`hl hl-${h.kind}`}>{h.text}</li>)}
    </ul>
  );
}
