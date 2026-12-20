import { useCallback, useMemo, useRef, useState } from 'react';
import type { ApprovalClient, ApprovalResult } from './Approval';
import { parseSSE } from './sse';

export interface Msg {
  role: 'user' | 'assistant';
  text: string;
  sources: string[];
  tools: string[];
  /** Pending changes this answer prepared; each waits for the user's Approve button. */
  approvals?: string[];
}

export type GetToken = (forceRefresh?: boolean) => Promise<string>;

const STATUS_MESSAGES: Record<number, string> = {
  403: 'You are not in the approved group for this assistant.',
  413: 'That message is too long.',
  429: 'The assistant is busy. Try again in a minute.',
};

// One function for the whole app: a new one per render would rebuild the approvals client every
// render, and each approval card would reload on every streamed chunk.
const defaultFetch: typeof fetch = (input, init) => fetch(input, init);

export function useChat(getToken: GetToken, fetchImpl: typeof fetch = defaultFetch) {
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
            else if (event === 'approval')
              updateLast((m) => ({ ...m, approvals: [...(m.approvals ?? []), data.approval_id] }));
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

  const approvals: ApprovalClient = useMemo(() => {
    const call = async (method: 'GET' | 'POST', path: string): Promise<ApprovalResult> => {
      const go = async (token: string) =>
        fetchImpl(`/api/approvals/${path}`, {
          method,
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
          body: method === 'POST' ? JSON.stringify({ conversation_id: conversationId.current }) : undefined,
        });
      let res = await go(await getToken());
      if (res.status === 401) res = await go(await getToken(true));
      let body = {};
      try {
        body = await res.json();
      } catch {
        /* empty or non-JSON body */
      }
      return { status: res.status, body };
    };
    return {
      get: (id) => call('GET', id),
      act: (id, action) => call('POST', `${id}/${action}`),
    };
  }, [getToken, fetchImpl]);

  return { messages, send, busy, error, approvals };
}
