import { act, renderHook, waitFor } from '@testing-library/react';
import { useChat } from '../useChat';

function sseResponse(blocks: string[], status = 200): Response {
  const enc = new TextEncoder();
  const body = new ReadableStream({
    start(c) {
      blocks.forEach((b) => c.enqueue(enc.encode(b)));
      c.close();
    },
  });
  return new Response(body, { status, headers: { 'content-type': 'text/event-stream' } });
}

const ev = (event: string, data: object) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const META = ev('meta', { conversation_id: 'c1', correlation_id: 'x1' });

test('appends streamed text deltas to one assistant message', async () => {
  const fetchImpl = vi.fn().mockResolvedValue(
    sseResponse([META, ev('text', { delta: 'There ' }), ev('text', { delta: 'are 11.' }), ev('done', { sources: [] })]),
  );
  const { result } = renderHook(() => useChat(async () => 'tok', fetchImpl));
  await act(() => result.current.send('hi'));
  expect(result.current.messages).toHaveLength(2);
  expect(result.current.messages[1]).toMatchObject({ role: 'assistant', text: 'There are 11.' });
  expect(result.current.busy).toBe(false);
});

test('records sources and tools from the stream', async () => {
  const fetchImpl = vi.fn().mockResolvedValue(
    sseResponse([
      META,
      ev('tool_calling', { tool: 'azure_platform_list_resources', source: 'azure' }),
      ev('text', { delta: 'ok' }),
      ev('done', { sources: ['azure'] }),
    ]),
  );
  const { result } = renderHook(() => useChat(async () => 'tok', fetchImpl));
  await act(() => result.current.send('hi'));
  expect(result.current.messages[1].sources).toEqual(['azure']);
  expect(result.current.messages[1].tools).toEqual(['azure_platform_list_resources']);
});

test('sends the conversation id on the second turn', async () => {
  const fetchImpl = vi
    .fn()
    .mockResolvedValueOnce(sseResponse([META, ev('done', { sources: [] })]))
    .mockResolvedValueOnce(sseResponse([META, ev('done', { sources: [] })]));
  const { result } = renderHook(() => useChat(async () => 'tok', fetchImpl));
  await act(() => result.current.send('one'));
  await act(() => result.current.send('two'));
  const body = JSON.parse(fetchImpl.mock.calls[1][1].body);
  expect(body).toEqual({ conversation_id: 'c1', message: 'two' });
});

test('retries once after 401', async () => {
  const getToken = vi.fn().mockResolvedValueOnce('old').mockResolvedValueOnce('new');
  const fetchImpl = vi
    .fn()
    .mockResolvedValueOnce(new Response('', { status: 401 }))
    .mockResolvedValueOnce(sseResponse([META, ev('text', { delta: 'ok' }), ev('done', { sources: [] })]));
  const { result } = renderHook(() => useChat(getToken, fetchImpl));
  await act(() => result.current.send('hi'));
  expect(getToken).toHaveBeenCalledTimes(2);
  expect(getToken).toHaveBeenLastCalledWith(true);
  expect(fetchImpl.mock.calls[1][1].headers.Authorization).toBe('Bearer new');
  expect(result.current.messages[1].text).toBe('ok');
  expect(result.current.error).toBeUndefined();
});

test('sets error and clears busy on error event', async () => {
  const fetchImpl = vi
    .fn()
    .mockResolvedValue(sseResponse([META, ev('error', { message: 'The assistant is busy.', status: 429 })]));
  const { result } = renderHook(() => useChat(async () => 'tok', fetchImpl));
  await act(() => result.current.send('hi'));
  await waitFor(() => expect(result.current.error).toBe('The assistant is busy.'));
  expect(result.current.busy).toBe(false);
});

test('sets error when stream ends without done', async () => {
  const fetchImpl = vi.fn().mockResolvedValue(sseResponse([META, ev('text', { delta: 'half' })]));
  const { result } = renderHook(() => useChat(async () => 'tok', fetchImpl));
  await act(() => result.current.send('hi'));
  expect(result.current.error).toMatch(/stopped/i);
  expect(result.current.busy).toBe(false);
});

test('shows a sign-in message on 403', async () => {
  const fetchImpl = vi.fn().mockResolvedValue(new Response('', { status: 403 }));
  const { result } = renderHook(() => useChat(async () => 'tok', fetchImpl));
  await act(() => result.current.send('hi'));
  expect(result.current.error).toMatch(/approved group/i);
});

// R2: changes wait for the user's Approve button
const AID = '3f2b8c1e-4d5a-4b6c-8d7e-9f0a1b2c3d4e';

test('approval events attach the pending change to the answer', async () => {
  const fetchImpl = vi.fn().mockResolvedValue(
    sseResponse([META, ev('text', { delta: 'Approve below.' }), ev('approval', { approval_id: AID }), ev('done', { sources: ['jira'] })]),
  );
  const { result } = renderHook(() => useChat(async () => 'tok', fetchImpl));
  await act(() => result.current.send('add a comment'));
  expect(result.current.messages[1].approvals).toEqual([AID]);
});

test('approving sends the user token and the conversation id', async () => {
  const fetchImpl = vi
    .fn()
    .mockResolvedValueOnce(sseResponse([META, ev('approval', { approval_id: AID }), ev('done', { sources: [] })]))
    .mockResolvedValueOnce(new Response(JSON.stringify({ status: 'done' }), { status: 200 }));
  const { result } = renderHook(() => useChat(async () => 'tok', fetchImpl));
  await act(() => result.current.send('add a comment'));
  let out: { status: number; body: { status?: string } } | undefined;
  await act(async () => {
    out = await result.current.approvals.act(AID, 'approve');
  });
  expect(out).toEqual({ status: 200, body: { status: 'done' } });
  const [url, init] = fetchImpl.mock.calls[1];
  expect(url).toBe(`/api/approvals/${AID}/approve`);
  expect(init.headers.Authorization).toBe('Bearer tok');
  expect(JSON.parse(init.body)).toEqual({ conversation_id: 'c1' });
});

test('the approvals client stays the same across renders with the default fetch', () => {
  const getToken = async () => 'tok';
  const { result, rerender } = renderHook(() => useChat(getToken));
  const first = result.current.approvals;
  rerender();
  expect(result.current.approvals).toBe(first);
});
