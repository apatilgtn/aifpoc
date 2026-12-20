import { useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { ApprovalCard, type ApprovalClient, stripApprovalMarkers } from './Approval';
import { badgeFor } from './badges';
import { Logo } from './Logo';
import type { Msg } from './useChat';

export const MAX_CHARS = 4000;

export const STARTERS = [
  'What resources are in rg-aifoundry-poc?',
  'Are there any active alerts?',
  'Show my open Jira issues',
  'List open P1 incidents in ServiceNow',
];

const TOOL_AREAS: [string, string][] = [
  ['azure_platform', 'Azure platform'],
  ['jira', 'Jira'],
  ['confluence', 'Confluence'],
  ['servicenow', 'ServiceNow'],
];

/** "azure_platform_active_alerts" -> "Checking Azure platform: active alerts" */
export function toolActivity(tool: string): string {
  for (const [prefix, area] of TOOL_AREAS) {
    if (tool.startsWith(prefix)) {
      const op = tool.slice(prefix.length).replace(/^_/, '').replace(/_/g, ' ');
      return op ? `Checking ${area}: ${op}` : `Checking ${area}`;
    }
  }
  return 'Checking data sources';
}

interface Props {
  messages: Msg[];
  busy: boolean;
  error?: string;
  onSend: (text: string) => void;
  approvals?: ApprovalClient;
}

function SendIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d="M4 12 20 4l-4 16-4-6.5L4 12Z" fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" />
    </svg>
  );
}

function Pending({ tools }: { tools: string[] }) {
  const label = tools.length ? toolActivity(tools[tools.length - 1]) : 'Thinking';
  return (
    <div className="pending" role="status">
      <span className="dots" aria-hidden="true">
        <span />
        <span />
        <span />
      </span>
      <span>{label}…</span>
    </div>
  );
}

export function Chat({ messages, busy, error, onSend, approvals }: Props) {
  const [draft, setDraft] = useState('');
  const endRef = useRef<HTMLDivElement>(null);
  const tooLong = draft.length > MAX_CHARS;
  const canSend = !busy && !tooLong && draft.trim().length > 0;

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: 'end' });
  }, [messages]);

  const submit = () => {
    if (!canSend) return;
    onSend(draft.trim());
    setDraft('');
  };

  return (
    <main className="chat">
      <div className="thread">
        {messages.length === 0 ? (
          <section className="welcome" aria-labelledby="welcome-title">
            <Logo size={48} />
            <h2 id="welcome-title">Ask Cloud Lens about your cloud operations</h2>
            <p>Live answers from Azure, Jira, Confluence and ServiceNow. Nothing is created or changed until you press Approve on the change.</p>
            <div className="starters">
              {STARTERS.map((q) => (
                <button key={q} type="button" className="starter" disabled={busy} onClick={() => onSend(q)}>
                  {q}
                </button>
              ))}
            </div>
          </section>
        ) : (
          <ol className="messages">
            {messages.map((m, i) => {
              const last = i === messages.length - 1;
              return (
                <li key={i} className={`msg msg-${m.role}`}>
                  {m.role === 'assistant' && (
                    <span className="avatar" aria-hidden="true">
                      <Logo size={28} />
                    </span>
                  )}
                  <div className="bubble">
                    {m.role === 'user' ? (
                      <div className="msg-text plain">{m.text}</div>
                    ) : m.text ? (
                      <div className="msg-text md">
                        <ReactMarkdown remarkPlugins={[remarkGfm]}>{stripApprovalMarkers(m.text)}</ReactMarkdown>
                      </div>
                    ) : busy && last ? (
                      <Pending tools={m.tools} />
                    ) : null}
                    {approvals &&
                      (m.approvals ?? []).map((id) => <ApprovalCard key={id} id={id} client={approvals} />)}
                    {m.role === 'assistant' && m.sources.length > 0 && (
                      <div className="badges">
                        <span className="badges-label">Source</span>
                        {m.sources.map((s) => {
                          const b = badgeFor(s);
                          return (
                            <span key={s} className={b.className}>
                              {b.label}
                            </span>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </li>
              );
            })}
          </ol>
        )}
        <div ref={endRef} />
      </div>

      <div className="composer-wrap">
        {error && (
          <div role="alert" className="error">
            {error}
          </div>
        )}
        <div className={`composer${tooLong ? ' over' : ''}`}>
          <textarea
            aria-label="Your question"
            value={draft}
            rows={1}
            placeholder="Ask about Azure, Jira, Confluence or ServiceNow…"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                submit();
              }
            }}
          />
          <button type="button" className="send" aria-label="Send" onClick={submit} disabled={!canSend}>
            <SendIcon />
          </button>
        </div>
        <div className="composer-meta">
          {tooLong ? (
            <span className="notice">Messages are limited to 4,000 characters.</span>
          ) : (
            <span>Enter to send · Shift+Enter for a new line</span>
          )}
          <span className={tooLong ? 'count over' : 'count'}>
            {draft.length.toLocaleString('en-AU')} / 4,000
          </span>
        </div>
      </div>
    </main>
  );
}
