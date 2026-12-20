import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ApprovalCard, stripApprovalMarkers } from '../Approval';

const AID = '3f2b8c1e-4d5a-4b6c-8d7e-9f0a1b2c3d4e';
const PENDING = {
  approval_id: AID,
  status: 'pending',
  system: 'Jira',
  action: 'Add a comment',
  target: 'OPS-9',
  details: { text: 'Rotated the keys' },
  requested_by: 'lee@contoso.test',
  expires_in_seconds: 600,
};

function client(actResult: { status: number; body: object }) {
  return {
    get: vi.fn().mockResolvedValue({ status: 200, body: PENDING }),
    act: vi.fn().mockResolvedValue(actResult),
  };
}

test('removes approval markers from the answer text', () => {
  expect(stripApprovalMarkers(`Approve below.\n\n[[approve:${AID}]]`)).toBe('Approve below.');
  expect(stripApprovalMarkers('Approve below.\n[[appro')).toBe('Approve below.');
});

test('shows the stored change, not the model text, and approves it', async () => {
  const c = client({
    status: 200,
    body: { ...PENDING, status: 'done', answer: { ok: true, data: [{ key: 'OPS-9', url: 'https://x/browse/OPS-9' }] } },
  });
  render(<ApprovalCard id={AID} client={c} />);
  expect(await screen.findByText('Rotated the keys')).toBeInTheDocument();
  expect(screen.getByText(/Add a comment/)).toBeInTheDocument();
  expect(screen.getByText(/OPS-9/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /approve/i }));
  await waitFor(() => expect(c.act).toHaveBeenCalledWith(AID, 'approve'));
  expect(await screen.findByText(/Done/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /approve/i })).toBeNull();
});

test('cancel calls the server and hides the buttons', async () => {
  const c = client({ status: 200, body: { ...PENDING, status: 'cancelled' } });
  render(<ApprovalCard id={AID} client={c} />);
  await screen.findByText('Rotated the keys');
  fireEvent.click(screen.getByRole('button', { name: /cancel/i }));
  await waitFor(() => expect(c.act).toHaveBeenCalledWith(AID, 'cancel'));
  expect(await screen.findByText(/Cancelled/)).toBeInTheDocument();
});

test('explains a refusal from the server', async () => {
  const c = client({ status: 403, body: { detail: 'not yours' } });
  render(<ApprovalCard id={AID} client={c} />);
  await screen.findByText('Rotated the keys');
  fireEvent.click(screen.getByRole('button', { name: /approve/i }));
  expect(await screen.findByRole('alert')).toHaveTextContent(/writer/i);
});

test('a failed change shows the system error', async () => {
  const c = client({
    status: 200,
    body: { ...PENDING, status: 'failed', answer: { ok: false, error_status: 404, error: 'Issue does not exist' } },
  });
  render(<ApprovalCard id={AID} client={c} />);
  await screen.findByText('Rotated the keys');
  fireEvent.click(screen.getByRole('button', { name: /approve/i }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Issue does not exist');
});

test('loads the change once, even when the chat re-renders it with a new client', async () => {
  const get = vi.fn().mockResolvedValue({ status: 200, body: PENDING });
  const make = () => ({ get, act: vi.fn() });
  const { rerender } = render(<ApprovalCard id={AID} client={make()} />);
  for (let i = 0; i < 5; i++) rerender(<ApprovalCard id={AID} client={make()} />);
  expect(await screen.findByText('Rotated the keys')).toBeInTheDocument();
  expect(get).toHaveBeenCalledTimes(1);
});
