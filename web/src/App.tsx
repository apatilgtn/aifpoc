import { AuthenticatedTemplate, MsalProvider, UnauthenticatedTemplate, useMsal } from '@azure/msal-react';
import { authMode, getToken, msal, scopes } from './auth';
import { Chat } from './Chat';
import { Logo } from './Logo';
import { useChat } from './useChat';

function ChatPage({ userName, onSignOut }: { userName: string; onSignOut?: () => void }) {
  const chat = useChat(getToken);
  const initials = userName
    .split(/[\s@.]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]!.toUpperCase())
    .join('');
  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <Logo />
          <div>
            <h1>Cloud Lens</h1>
            <span className="tagline">Cloud operations assistant</span>
          </div>
        </div>
        <span className="pill" title="Changes are made only after you press Approve">
          Approve before change
        </span>
        <div className="user">
          <span className="initials" aria-hidden="true">
            {initials || '?'}
          </span>
          <span className="who">{userName}</span>
          {onSignOut && (
            <button type="button" className="link" onClick={onSignOut}>
              Sign out
            </button>
          )}
        </div>
      </header>
      <Chat messages={chat.messages} busy={chat.busy} error={chat.error} onSend={chat.send} approvals={chat.approvals} />
      <footer>Answers come from live Azure, Jira, Confluence and ServiceNow data through the Foundry agent. Azure is read-only; other changes run only after you approve them.</footer>
    </div>
  );
}

function SignedIn() {
  const { instance, accounts } = useMsal();
  const account = accounts[0];
  return (
    <ChatPage
      userName={account?.name ?? account?.username ?? ''}
      onSignOut={() => instance.logoutRedirect({ account })}
    />
  );
}

export default function App() {
  if (authMode === 'none' || !msal) return <ChatPage userName="local (no sign-in)" />;
  return (
    <MsalProvider instance={msal}>
      <AuthenticatedTemplate>
        <SignedIn />
      </AuthenticatedTemplate>
      <UnauthenticatedTemplate>
        <div className="signin">
          <div className="signin-card">
            <Logo size={56} />
            <h1>Cloud Lens</h1>
            <p>One window into Azure, Jira, Confluence and ServiceNow. Sign in with your work account to continue.</p>
            <button type="button" className="primary" onClick={() => msal!.loginRedirect({ scopes })}>
              Sign in with Microsoft
            </button>
            <span className="signin-note">Access is limited to approved members.</span>
          </div>
        </div>
      </UnauthenticatedTemplate>
    </MsalProvider>
  );
}
