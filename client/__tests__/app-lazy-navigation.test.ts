/**
 * @file The host App must retain its v6 loading feedback after the router upgrade.
 * A separate process imports the actual mounting entry and delays its real Login module.
 * Removing App's transition opt-out must fail at the visible pending-route boundary.
 */
import { expect, test } from 'bun:test';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

interface NavigationResult {
  initialPage: boolean;
  pending: { requested: boolean; loading: boolean; loginMounted: boolean; pathname: string };
  settled: boolean;
  unexpectedRequests: string[];
}

async function inspectHostNavigation(): Promise<NavigationResult> {
  const root = resolve(import.meta.dir, '../..');
  const fixture = fileURLToPath(new URL('../../test/fixtures/app-lazy-navigation.ts', import.meta.url));
  const child = Bun.spawn([process.execPath, fixture], {
    cwd: root,
    env: { ...process.env, NODE_ENV: 'test' },
    stdout: 'pipe',
    stderr: 'pipe',
  });
  const deadline = setTimeout(() => child.kill('SIGKILL'), 10_000);
  try {
    const [exitCode, stdout, stderr] = await Promise.all([
      child.exited,
      new Response(child.stdout).text(),
      new Response(child.stderr).text(),
    ]);
    if (exitCode !== 0) throw new Error(`Actual App navigation probe failed (${exitCode}):\n${stderr}\n${stdout}`);
    const line = stdout.split('\n').find((entry) => entry.startsWith('HOST_LAZY_RESULT '));
    if (!line) throw new Error(`Actual App probe returned no observation:\n${stdout}\n${stderr}`);
    return JSON.parse(line.slice('HOST_LAZY_RESULT '.length)) as NavigationResult;
  } finally {
    clearTimeout(deadline);
    if (child.exitCode === null) child.kill('SIGKILL');
  }
}

test('host App shows its loading fallback while the next real lazy route is pending', async () => {
  const actual = await inspectHostNavigation();
  expect(actual.initialPage).toBe(true);
  expect(actual.pending.requested).toBe(true);
  expect(actual.pending.pathname).toBe('/login');
  expect(actual.pending.loginMounted).toBe(false);
  expect(actual.pending.loading).toBe(true);
  expect(actual.settled).toBe(true);
  expect(actual.unexpectedRequests).toEqual([]);
}, 15_000);
