import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import { msal } from './auth';
import '@fontsource-variable/inter';
import './styles.css';

async function start() {
  if (msal) {
    await msal.initialize();
    const result = await msal.handleRedirectPromise();
    const account = result?.account ?? msal.getAllAccounts()[0];
    if (account) msal.setActiveAccount(account);
  }
  ReactDOM.createRoot(document.getElementById('root')!).render(
    <React.StrictMode>
      <App />
    </React.StrictMode>,
  );
}

start();
