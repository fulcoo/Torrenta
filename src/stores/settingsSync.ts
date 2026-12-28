import { onScopeDispose } from 'vue';
import { appApiPath } from '@/services/api';

// One writer per store. A successful GET (including {}) is required before a full POST.
export function useSettingsSync<T>(
  snapshot: () => T,
  hydrate: (data: Record<string, any>, baseline: T) => void,
  canSync: () => boolean,
) {
  let baseline: T | undefined;
  let ready = false;
  let dirty = false;
  let busy: Promise<void> | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let backoff = 2000;
  let session = new AbortController();

  function schedule(delay: number) {
    clearTimeout(timer);
    timer = setTimeout(() => void flush(), delay);
  }

  function scheduleServerSync(delay = 500) {
    dirty = true;
    schedule(delay);
  }

  async function sync(signal: AbortSignal) {
    const endpoint = appApiPath('user-settings');
    const controller = new AbortController();
    const abort = () => controller.abort();
    signal.addEventListener('abort', abort);
    const timeout = setTimeout(abort, 10000);
    try {
      if (!ready) {
        baseline ??= JSON.parse(JSON.stringify(snapshot())) as T;
        const response = await fetch(endpoint, { signal: controller.signal });
        if (!response.ok) throw new Error(String(response.status));
        const data = await response.json();
        if (signal.aborted) return;
        if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Error('Invalid settings');
        hydrate(data, baseline);
        baseline = undefined;
        ready = true;
      } else if (dirty) {
        dirty = false;
        const response = await fetch(endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(snapshot()),
          signal: controller.signal,
        });
        if (!response.ok) throw new Error(String(response.status));
      }
      if (signal.aborted) return;
      backoff = 2000;
      if (dirty) schedule(0);
    } catch {
      if (signal.aborted) return;
      if (ready) dirty = true;
      schedule(backoff);
      backoff = Math.min(backoff * 2, 60000);
    } finally {
      clearTimeout(timeout);
      signal.removeEventListener('abort', abort);
    }
  }

  function flush() {
    if (busy) return busy;
    if (typeof fetch === 'undefined' || !canSync()) return;
    clearTimeout(timer);
    const signal = session.signal;
    busy = sync(signal).finally(() => {
      if (!signal.aborted) busy = undefined;
    });
    return busy;
  }

  async function loadServerSettings() {
    if (!ready) await flush();
  }

  async function persistSettingsToServer() {
    dirty = true;
    await flush();
  }

  function resetSettingsSync() {
    session.abort();
    session = new AbortController();
    clearTimeout(timer);
    busy = undefined;
    baseline = undefined;
    ready = dirty = false;
    backoff = 2000;
  }

  const online = () => {
    if (dirty || baseline) void flush();
  };
  window.addEventListener('online', online);
  onScopeDispose(() => {
    window.removeEventListener('online', online);
    resetSettingsSync();
  });
  return { scheduleServerSync, loadServerSettings, persistSettingsToServer, resetSettingsSync };
}
