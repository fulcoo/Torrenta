import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia, disposePinia } from 'pinia';
import { useAppStore } from '../app';

const request = vi.fn();
const ok = (data = {}) => ({ ok: true, json: async () => data });
let pinia: ReturnType<typeof createPinia>;

beforeEach(() => {
  localStorage.clear();
  pinia = createPinia();
  setActivePinia(pinia);
  vi.useFakeTimers();
  vi.stubGlobal('fetch', request.mockReset());
});

afterEach(() => {
  disposePinia(pinia);
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('waits for a slow GET and merges local edits before the first POST', async () => {
  let release!: (value: unknown) => void;
  request.mockReturnValueOnce(new Promise(resolve => { release = resolve; })).mockResolvedValue(ok());
  const store = useAppStore();
  const loading = store.loadServerSettings();
  store.setTheme('light');
  store.addCategory('Movies', '/local');
  await vi.advanceTimersByTimeAsync(1500);
  expect(request).toHaveBeenCalledTimes(1);
  release(ok({
    appearance: { theme: 'dark', hideSpeedCard: true },
    category_mapping: { categoryConfigs: [{ name: 'Movies', paths: ['/remote'] }] },
  }));
  await loading;
  await vi.advanceTimersByTimeAsync(1);
  expect(request).toHaveBeenCalledTimes(2);
  expect(JSON.parse(request.mock.calls[1][1].body)).toMatchObject({
    appearance: { theme: 'light', hideSpeedCard: true },
    category_mapping: { categoryConfigs: [{ name: 'Movies', paths: ['/local', '/remote'] }] },
  });
});

it('retries failed reads before writing, then retries failed writes on reconnect and timer', async () => {
  request.mockRejectedValueOnce(Error('offline')).mockResolvedValueOnce(ok())
    .mockResolvedValueOnce({ ok: false, status: 503 }).mockRejectedValueOnce(Error('offline'))
    .mockResolvedValue(ok());
  const store = useAppStore();
  await store.loadServerSettings();
  store.setLocale('zh');
  await vi.advanceTimersByTimeAsync(501);
  expect(request.mock.calls.map(([, init]) => init.method ?? 'GET')).toEqual(['GET', 'GET', 'POST']);
  window.dispatchEvent(new Event('online'));
  await vi.advanceTimersByTimeAsync(4001);
  expect(request).toHaveBeenCalledTimes(5);
  expect(JSON.parse(request.mock.calls[4][1].body).appearance.locale).toBe('zh');
  await vi.advanceTimersByTimeAsync(60000);
  expect(request).toHaveBeenCalledTimes(5);
});

it('serializes writes and cancels pending retries on logout', async () => {
  let release!: (value: unknown) => void;
  request.mockResolvedValueOnce(ok()).mockReturnValueOnce(new Promise(resolve => { release = resolve; }))
    .mockRejectedValue(Error('offline'));
  const store = useAppStore();
  await store.loadServerSettings();
  await vi.advanceTimersByTimeAsync(1000);
  expect(request).toHaveBeenCalledTimes(1);
  store.setTheme('one');
  await vi.advanceTimersByTimeAsync(501);
  store.setTheme('two');
  await vi.advanceTimersByTimeAsync(501);
  expect(request).toHaveBeenCalledTimes(2);
  release(ok());
  await vi.advanceTimersByTimeAsync(2);
  expect(JSON.parse(request.mock.calls[2][1].body).appearance.theme).toBe('two');
  store.resetSettingsSync();
  await vi.advanceTimersByTimeAsync(60000);
  expect(request).toHaveBeenCalledTimes(3);
});
