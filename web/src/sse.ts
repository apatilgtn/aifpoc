export interface SSEEvent {
  event: string;
  data: any;
}

/** Parse server-sent events. Returns complete events and the unfinished remainder. */
export function parseSSE(chunk: string, buffer: string): { events: SSEEvent[]; rest: string } {
  const text = (buffer + chunk).replace(/\r\n/g, '\n');
  const blocks = text.split('\n\n');
  const rest = blocks.pop() ?? '';
  const events: SSEEvent[] = [];
  for (const block of blocks) {
    let event = 'message';
    const data: string[] = [];
    for (const line of block.split('\n')) {
      if (line.startsWith(':')) continue;
      if (line.startsWith('event:')) event = line.slice(6).trim();
      else if (line.startsWith('data:')) data.push(line.slice(5).trim());
    }
    if (data.length) events.push({ event, data: JSON.parse(data.join('\n')) });
  }
  return { events, rest };
}
