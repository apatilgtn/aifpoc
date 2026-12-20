import { useEffect, useRef, useState } from 'react';

/** A pending change stored by the tools service, waiting for the requester's approval (review R2). */
export interface ApprovalView {
  approval_id: string;
  status: string;
  system: string;
  action: string;
  target: string;
  details: Record<string, unknown>;
  requested_by: string;
  expires_in_seconds: number;
  answer?: { ok: boolean; data?: Record<string, unknown>[]; error?: string };
}

export interface ApprovalResult {
  status: number;
  body: Partial<ApprovalView> & { detail?: string };
}

export interface ApprovalClient {
  get: (id: string) => Promise<ApprovalResult>;
  act: (id: string, action: 'approve' | 'cancel') => Promise<ApprovalResult>;
}

/** The agent ends a reply with [[approve:<id>]]; the card replaces it. Also hides a half-streamed marker. */
export function stripApprovalMarkers(text: string): string {
  return text
    .replace(/\[\[approve:[0-9a-f-]{36}\]\]/g, '')
    .replace(/\[\[a?p?p?r?o?v?e?:?[0-9a-f-]*\]?$/, '')
    .trimEnd();
}

const REFUSALS: Record<number, string> = {
  401: 'Your sign-in has expired. Refresh the page and try again.',
  403: 'Only the Cloud Lens writer who asked for this change can approve it.',
  404: 'This change is no longer available. Ask Cloud Lens again.',
  409: 'This change has already been approved or cancelled.',
  410: 'This change expired before it was approved. Ask Cloud Lens again.',
  429: 'Too many requests. Try again in a minute.',
};

const LABELS: Record<string, string> = {
  text: 'Text',
  to_status: 'New status',
  summary: 'Summary',
  issue_type: 'Type',
  description: 'Description',
  title: 'Title',
  body: 'Page text',
  parent_id: 'Parent page',
  short_description: 'Short description',
  urgency: 'Urgency',
  impact: 'Impact',
  assignment_group: 'Assignment group',
  work_note: 'Work note',
  comment: 'Comment',
  state: 'New state',
};

function resultLink(view: ApprovalView): { label: string; url?: string } | null {
  const row = view.answer?.data?.[0];
  if (!row) return null;
  const label = String(row.key ?? row.number ?? row.title ?? row.id ?? '');
  const url = typeof row.url === 'string' ? row.url : undefined;
  return label ? { label, url } : null;
}

export function ApprovalCard({ id, client }: { id: string; client: ApprovalClient }) {
  const [view, setView] = useState<ApprovalView | null>(null);
  const [problem, setProblem] = useState<string | undefined>();
  const [working, setWorking] = useState(false);
  // Load the stored change once per id. The client is read through a ref so that a parent that
  // re-renders (for example while an answer streams) cannot make the card call the API again.
  const clientRef = useRef(client);
  clientRef.current = client;

  useEffect(() => {
    let live = true;
    clientRef.current
      .get(id)
      .then((r) => {
        if (!live) return;
        if (r.status === 200) setView(r.body as ApprovalView);
        else setProblem(REFUSALS[r.status] ?? 'This change could not be loaded.');
      })
      .catch(() => live && setProblem('This change could not be loaded.'));
    return () => {
      live = false;
    };
  }, [id]);

  const act = async (action: 'approve' | 'cancel') => {
    setWorking(true);
    setProblem(undefined);
    try {
      const r = await client.act(id, action);
      if (r.status !== 200) {
        setProblem(REFUSALS[r.status] ?? r.body.detail ?? 'The change could not be completed.');
        return;
      }
      const next = { ...view!, ...(r.body as ApprovalView) };
      setView(next);
      if (next.answer && next.answer.ok === false) setProblem(next.answer.error ?? 'The system refused the change.');
    } catch {
      setProblem('Cloud Lens could not be reached. The change was not confirmed.');
    } finally {
      setWorking(false);
    }
  };

  if (!view) {
    return (
      <div className="approval" aria-busy={!problem}>
        {problem ? <div role="alert">{problem}</div> : <span className="approval-muted">Loading the change…</span>}
      </div>
    );
  }

  const link = resultLink(view);
  const status = view.status;
  const details = Object.entries(view.details ?? {}).filter(([, v]) => v !== null && v !== '');

  return (
    <section className={`approval approval-${status}`} aria-label="Change waiting for approval">
      <header className="approval-head">
        <span className="approval-title">
          {view.action} · {view.system} · {view.target}
        </span>
        <span className="approval-status">
          {status === 'pending' && 'Waiting for your approval'}
          {status === 'done' && 'Done'}
          {status === 'partial' && 'Done, with a warning'}
          {status === 'failed' && 'Failed'}
          {status === 'unknown' && 'Result unknown'}
          {status === 'cancelled' && 'Cancelled'}
          {status === 'expired' && 'Expired'}
          {status === 'executing' && 'In progress'}
        </span>
      </header>
      {details.length > 0 && (
        <dl className="approval-details">
          {details.map(([k, v]) => (
            <div key={k}>
              <dt>{LABELS[k] ?? k}</dt>
              <dd>{String(v)}</dd>
            </div>
          ))}
        </dl>
      )}
      {(status === 'done' || status === 'partial') && link && (
        <p className="approval-result">
          {link.url ? (
            <a href={link.url} target="_blank" rel="noreferrer">
              {link.label}
            </a>
          ) : (
            link.label
          )}
        </p>
      )}
      {problem && (
        <div role="alert" className="approval-problem">
          {problem}
        </div>
      )}
      {status === 'pending' && (
        <div className="approval-actions">
          <button type="button" className="primary" disabled={working} onClick={() => act('approve')}>
            {working ? 'Working…' : 'Approve'}
          </button>
          <button type="button" className="secondary" disabled={working} onClick={() => act('cancel')}>
            Cancel
          </button>
          <span className="approval-muted">Nothing changes in {view.system} until you approve. Stamped with your name.</span>
        </div>
      )}
    </section>
  );
}
