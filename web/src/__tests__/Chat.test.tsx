import { fireEvent, render, screen } from '@testing-library/react';
import { Chat } from '../Chat';

const noop = vi.fn();

test('shows Azure badge on answer with azure source', () => {
  render(
    <Chat
      busy={false}
      onSend={noop}
      messages={[
        { role: 'user', text: 'q', sources: [], tools: [] },
        { role: 'assistant', text: 'a', sources: ['azure'], tools: [] },
      ]}
    />,
  );
  expect(screen.getByText('Azure')).toBeInTheDocument();
});

test('disables send while busy', () => {
  render(<Chat busy={true} onSend={noop} messages={[]} />);
  expect(screen.getByRole('button', { name: /send/i })).toBeDisabled();
});

test('blocks messages over 4000 characters with a visible notice', () => {
  const onSend = vi.fn();
  render(<Chat busy={false} onSend={onSend} messages={[]} />);
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'x'.repeat(4001) } });
  expect(screen.getByText(/4,000 characters/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /send/i })).toBeDisabled();
});

test('sends trimmed text and clears the box', () => {
  const onSend = vi.fn();
  render(<Chat busy={false} onSend={onSend} messages={[]} />);
  const box = screen.getByRole('textbox') as HTMLTextAreaElement;
  fireEvent.change(box, { target: { value: '  hello  ' } });
  fireEvent.click(screen.getByRole('button', { name: /send/i }));
  expect(onSend).toHaveBeenCalledWith('hello');
  expect(box.value).toBe('');
});

test('shows the error text', () => {
  render(<Chat busy={false} onSend={noop} messages={[]} error="The assistant is busy." />);
  expect(screen.getByRole('alert')).toHaveTextContent('The assistant is busy.');
});

test('renders assistant markdown as real lists and bold text', () => {
  render(
    <Chat
      busy={false}
      onSend={noop}
      messages={[{ role: 'assistant', text: 'Found:\n\n- **acreg5r**\n- kv-aifpoc', sources: [], tools: [] }]}
    />,
  );
  expect(screen.getAllByRole('listitem').length).toBeGreaterThanOrEqual(2);
  expect(screen.getByText('acreg5r').tagName).toBe('STRONG');
});

test('keeps user text as plain text, not markdown', () => {
  render(<Chat busy={false} onSend={noop} messages={[{ role: 'user', text: '**not bold**', sources: [], tools: [] }]} />);
  expect(screen.getByText('**not bold**')).toBeInTheDocument();
});

test('starter questions on an empty chat send the question', () => {
  const onSend = vi.fn();
  render(<Chat busy={false} onSend={onSend} messages={[]} />);
  fireEvent.click(screen.getByRole('button', { name: /active alerts/i }));
  expect(onSend).toHaveBeenCalledWith(expect.stringMatching(/active alerts/i));
});

test('shows which tool is being checked while the answer is pending', () => {
  render(
    <Chat
      busy={true}
      onSend={noop}
      messages={[
        { role: 'user', text: 'q', sources: [], tools: [] },
        { role: 'assistant', text: '', sources: [], tools: ['azure_platform_active_alerts'] },
      ]}
    />,
  );
  expect(screen.getByText(/checking azure platform/i)).toBeInTheDocument();
});

test('names Confluence and ServiceNow work in the activity line and badges', async () => {
  const { toolActivity } = await import('../Chat');
  expect(toolActivity('confluence_search_pages')).toBe('Checking Confluence: search pages');
  expect(toolActivity('servicenow_create_incident')).toBe('Checking ServiceNow: create incident');
  render(
    <Chat busy={false} onSend={noop}
      messages={[{ role: 'assistant', text: 'a', sources: ['confluence', 'servicenow'], tools: [] }]} />,
  );
  expect(screen.getByText('Confluence')).toBeInTheDocument();
  expect(screen.getByText('ServiceNow')).toBeInTheDocument();
});
