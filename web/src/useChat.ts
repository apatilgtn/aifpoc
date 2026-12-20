import { useCallback, useRef, useState } from 'react';
import { parseSSE } from './sse';

export interface Msg {
  role: 'user' | 'assistant';
  text: string;
  sources: string[];
  tools: string[];
}

export type GetToken = (forceRefresh?: boolean) => Promise<string>;

const STATUS_MESSAGES: Record<number, string> = {
  403: 'You are not in the approved group for this assistant.',
  413: 'That message is too long.',
  429: 'The assistant is busy. Try again in a minute.',
};

export function useChat(getToken: GetToken, fetchImpl: typeof fetch = fetch.bind(globalThis)) {
  const [messages, setMessages] = useState<Msg[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | undefined>();
  const conversationId = useRef<string | null>(null);

  const updateLast = (fn: (m: Msg) => Msg) =>
    setMessages((all) => [...all.slice(0, -1), fn(all[all.length - 1])]);

  const send = useCallback(
    async (text: string) => {
      setError(undefined);
      setBusy(true);
      setMessages((all) => [
        ...all,
        { role: 'user', text, sources: [], tools: [] },
        { role: 'assistant', text: '', sources: [], tools: [] },
      ]);
      const post = async (token: string) =>
        fetchImpl('/api/chat', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
          body: JSON.stringify({ conversation_id: conversationId.current, message: text }),
        });
      try {
        let res = await post(await getToken());
        if (res.status === 401) res = await post(await getToken(true));
        if (res.status !== 200 || !res.body) {
          setError(STATUS_MESSAGES[res.status] ?? 'The assistant could not answer.');
          return;
        }
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        let finished = false;
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          const parsed = parseSSE(decoder.decode(value, { stream: true }), buffer);
          buffer = parsed.rest;
          for (const { event, data } of parsed.events) {
            if (event === 'meta') conversationId.current = data.conversation_id;
            else if (event === 'text') updateLast((m) => ({ ...m, text: m.text + data.delta }));
            else if (event === 'tool_calling') updateLast((m) => ({ ...m, tools: [...m.tools, data.tool] }));
            else if (event === 'done') {
              finished = true;
              updateLast((m) => ({ ...m, sources: data.sources }));
            } else if (event === 'error') {
              finished = true;
              setError(data.message);
            }
          }
        }
        if (!finished) setError('The answer stopped part-way. Try again.');
      } catch {
        setError('The assistant could not be reached.');
      } finally {
        setBusy(false);
      }
    },
    [getToken, fetchImpl],
  );

  return { messages, send, busy, error };
}
