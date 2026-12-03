/**
 * @file Isolated host-App probe for a delayed real lazy route.
 * Accessed by client/__tests__/app-lazy-navigation.test.ts in a fresh Bun process.
 * Only the Login source read is delayed; App, its router and both pages stay real.
 */
import '../setup';
import { plugin } from 'bun';
import { act } from 'react';

Object.assign(globalThis, {
  IS_REACT_ACT_ENVIRONMENT: true,
  location: window.location,
  history: window.history,
  self: window,
});
window.history.replaceState({}, '', '/auth/error?error=access_denied');
const mount = document.createElement('div');
mount.id = 'root';
document.body.append(mount);
const unexpectedRequests: string[] = [];
// Model only the real unauthenticated HTTP boundary, without contacting a service.
globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
  const url = new URL(input instanceof Request ? input.url : String(input), window.location.origin);
  const method = (init?.method ?? (input instanceof Request ? input.method : 'GET')).toUpperCase();
  if (url.origin === window.location.origin && method === 'GET' && url.pathname === '/api/auth/me') {
    return Response.json({ error: 'No access token provided', code: 'UNAUTHORIZED' }, { status: 401 });
  }
  if (url.origin === window.location.origin && method === 'POST' && url.pathname === '/api/auth/refresh') {
    return Response.json({ code: 'NO_REFRESH_TOKEN' }, { status: 401 });
  }
  unexpectedRequests.push(`${method} ${url.origin}${url.pathname}`);
  throw new Error('Unexpected network access in the isolated host-App probe');
}) as typeof fetch;

let releaseLogin = () => {};
let requested = false;
const heldLogin = new Promise<void>((resolve) => {
  releaseLogin = resolve;
});
plugin({
  name: 'delay-real-login-source',
  setup(build) {
    build.onLoad({ filter: /\/client\/pages\/Login\.tsx$/ }, async ({ path }) => {
      requested = true;
      await heldLogin;
      return { loader: 'tsx', contents: await Bun.file(path).text() };
    });
  },
});

async function waitFor(predicate: () => boolean, label: string): Promise<void> {
  const deadline = Date.now() + 3000;
  while (!predicate()) {
    if (Date.now() >= deadline) throw new Error(`Timed out waiting for ${label}`);
    await act(async () => {
      await Bun.sleep(10);
    });
  }
}

function showsLoading(): boolean {
  return Array.from(mount.querySelectorAll('span')).some((span) => span.textContent === 'Loading...');
}

async function inspectNavigation() {
  await act(async () => {
    await import('../../client/App');
  });
  await waitFor(() => mount.textContent?.includes('Authentication Failed') === true, 'the real AuthError page');
  const initialPage = mount.textContent?.includes('Authentication Failed') === true;
  const loginLink = mount.querySelector<HTMLAnchorElement>('a[href="/login"]');
  if (!loginLink) throw new Error('The real AuthError page has no Back to Login link');
  await act(async () => {
    loginLink.dispatchEvent(new MouseEvent('click', { bubbles: true, button: 0 }));
    await Bun.sleep(0);
  });
  await waitFor(() => requested, 'the real Login module request');
  const pending = {
    requested,
    loading: showsLoading(),
    loginMounted: mount.querySelector('[data-testid="LoginPage"]') !== null,
    pathname: window.location.pathname,
  };
  releaseLogin();
  await waitFor(() => mount.querySelector('[data-testid="LoginPage"]') !== null, 'the real Login page');
  return { initialPage, pending, settled: !showsLoading(), unexpectedRequests };
}

try {
  const result = await inspectNavigation();
  await Bun.write(Bun.stdout, `HOST_LAZY_RESULT ${JSON.stringify(result)}\n`);
  process.exit(0);
} catch (error) {
  releaseLogin();
  console.error(error);
  process.exit(1);
}
