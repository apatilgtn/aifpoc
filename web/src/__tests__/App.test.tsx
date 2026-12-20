import { render, screen } from '@testing-library/react';

vi.mock('../auth', () => ({ authMode: 'none', msal: null, scopes: [], getToken: async () => '' }));

test('shows the Cloud Lens brand in the header', async () => {
  const { default: App } = await import('../App');
  render(<App />);
  expect(screen.getByRole('heading', { level: 1, name: /cloud lens/i })).toBeInTheDocument();
});
