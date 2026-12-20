import { parseSSE } from '../sse';

test('parses events split across chunks', () => {
  const first = parseSSE('event: text\ndata: {"delta":"Hel', '');
  expect(first.events).toEqual([]);
  const second = parseSSE('lo"}\n\nevent: done\ndata: {"sources":["azure"]}\n\n', first.rest);
  expect(second.events).toEqual([
    { event: 'text', data: { delta: 'Hello' } },
    { event: 'done', data: { sources: ['azure'] } },
  ]);
  expect(second.rest).toBe('');
});

test('ignores comment lines', () => {
  const out = parseSSE(': keep-alive\n\nevent: text\ndata: {"delta":"a"}\n\n', '');
  expect(out.events).toEqual([{ event: 'text', data: { delta: 'a' } }]);
});

test('handles CRLF line endings', () => {
  const out = parseSSE('event: text\r\ndata: {"delta":"a"}\r\n\r\n', '');
  expect(out.events).toEqual([{ event: 'text', data: { delta: 'a' } }]);
});
