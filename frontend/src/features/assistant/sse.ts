/** Parse the server-sent events of POST /api/v1/ai/chat (format: ai/gateway.py) from a fetch() body. */

export interface SseEvent { event: string; data: unknown }

/** Feed text as it arrives; complete events come out, a partial one waits for the next piece. */
export class SseParser {
  private buffer = "";

  push(text: string): SseEvent[] {
    this.buffer += text.replace(/\r\n/g, "\n");
    const out: SseEvent[] = [];
    let cut: number;
    while ((cut = this.buffer.indexOf("\n\n")) >= 0) {
      const block = this.buffer.slice(0, cut);
      this.buffer = this.buffer.slice(cut + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      }
      if (!data.length) continue;
      try {
        out.push({ event, data: JSON.parse(data.join("\n")) });
      } catch {
        /* not JSON: ignore */
      }
    }
    return out;
  }
}
