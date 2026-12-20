import { InteractionRequiredAuthError, PublicClientApplication } from '@azure/msal-browser';

const env = import.meta.env;
export const authMode: 'entra' | 'none' = env.VITE_AUTH_MODE === 'none' ? 'none' : 'entra';

export const msal =
  authMode === 'none'
    ? null
    : new PublicClientApplication({
        auth: {
          clientId: env.VITE_ENTRA_CLIENT_ID,
          authority: `https://login.microsoftonline.com/${env.VITE_ENTRA_TENANT_ID}`,
          redirectUri: window.location.origin,
        },
        cache: { cacheLocation: 'sessionStorage' },
      });

export const scopes: string[] = env.VITE_ENTRA_API_SCOPE ? [env.VITE_ENTRA_API_SCOPE] : [];

export async function getToken(forceRefresh = false): Promise<string> {
  if (!msal) return 'local';
  const account = msal.getActiveAccount() ?? msal.getAllAccounts()[0];
  try {
    const result = await msal.acquireTokenSilent({ scopes, account, forceRefresh });
    return result.accessToken;
  } catch (e) {
    if (e instanceof InteractionRequiredAuthError) await msal.acquireTokenRedirect({ scopes });
    throw e;
  }
}
