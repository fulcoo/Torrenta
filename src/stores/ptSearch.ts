import { defineStore } from 'pinia';
import { reactive, ref } from 'vue';
import { pt, type Row, type Site, type Media } from '@/services/ptApi';
import { identify } from '@/utils/ptResults';

export const SEARCH_INACTIVITY_TTL_MS = 15 * 60 * 1000;
export const SEARCH_HARD_TTL_MS = 30 * 60 * 1000;

export const createDefaultFilters = () => ({
  site: '',
  category: '',
  promo: '',
  resolution: '',
  videoCodec: '',
  source: '',
  status: '',
  min: '',
  max: '',
  minimum: '',
  since: '',
  until: '',
  include: '',
  exclude: '',
});

interface SiteState { state: string; count: number; elapsed: number; cached?: boolean; partial?: boolean }

export const usePtSearchStore = defineStore('ptSearch', () => {
  const rows = ref<Row[]>([]);
  const media = ref<Record<string, Media>>({});
  const states = ref<Record<string, SiteState>>({});
  const running = ref(false);
  const lastQuery = ref('');
  const query = ref('');
  const selectedSiteIds = ref<string[]>([]);
  const sitesInitialized = ref(false);
  const sort = ref<'seeders' | 'size' | 'publishTime'>('seeders');
  const advanced = ref(false);
  const filters = reactive(createDefaultFilters());
  const addedHashes = reactive(new Set<string>());
  const lastActiveAt = ref(0);
  const searchedAt = ref(0);
  const ownerKey = ref('');
  const requested = reactive(new Set<string>());
  let controller: AbortController | undefined;
  let id = '';
  let expiryTimer: ReturnType<typeof setTimeout> | undefined;

  function clearExpiryTimer() {
    if (expiryTimer !== undefined) {
      clearTimeout(expiryTimer);
      expiryTimer = undefined;
    }
  }

  function isExpired(now = Date.now()): boolean {
    if (!lastQuery.value || running.value) return false;
    const inactiveExpired = lastActiveAt.value > 0 && now - lastActiveAt.value >= SEARCH_INACTIVITY_TTL_MS;
    const hardExpired = searchedAt.value > 0 && now - searchedAt.value >= SEARCH_HARD_TTL_MS;
    return inactiveExpired || hardExpired;
  }

  function scheduleExpiry() {
    clearExpiryTimer();
    if (!lastQuery.value || running.value) return;
    const now = Date.now();
    const inactivityLeft = lastActiveAt.value > 0
      ? SEARCH_INACTIVITY_TTL_MS - (now - lastActiveAt.value)
      : SEARCH_INACTIVITY_TTL_MS;
    const hardLeft = searchedAt.value > 0
      ? SEARCH_HARD_TTL_MS - (now - searchedAt.value)
      : SEARCH_HARD_TTL_MS;
    const remaining = Math.min(inactivityLeft, hardLeft);
    if (remaining <= 0) {
      reset();
      return;
    }
    expiryTimer = setTimeout(() => {
      expiryTimer = undefined;
      if (!running.value) reset();
    }, remaining);
  }

  function touch(): boolean {
    if (isExpired()) {
      reset();
      return false;
    }
    if (lastQuery.value) {
      lastActiveAt.value = Date.now();
      scheduleExpiry();
    }
    return true;
  }

  function syncOwner(nextOwnerKey: string): boolean {
    const changed = Boolean(ownerKey.value && ownerKey.value !== nextOwnerKey);
    if (changed) {
      reset();
    }
    ownerKey.value = nextOwnerKey;
    return changed;
  }

  function clearFilters() {
    Object.assign(filters, createDefaultFilters());
  }

  function cancel() {
    controller?.abort();
    if (running.value) void pt('search/cancel', { searchId: id }).catch(() => {});
    for (const state of Object.values(states.value)) {
      if (['waiting', 'searching'].includes(state.state)) state.state = 'cancelled';
    }
    running.value = false;
  }

  function reset() {
    clearExpiryTimer();
    cancel();
    rows.value = [];
    states.value = {};
    media.value = {};
    requested.clear();
    addedHashes.clear();
    lastQuery.value = '';
    lastActiveAt.value = 0;
    searchedAt.value = 0;
  }

  async function runWorkers(q: string, targetSites: Site[], refresh: boolean, signal: AbortSignal, searchId: string) {
    const queue = [...targetSites];
    for (const s of targetSites) states.value[s.id] = { state: 'waiting', count: 0, elapsed: 0 };
    async function worker() {
      while (queue.length && !signal.aborted) {
        const site = queue.shift()!;
        const state = states.value[site.id]!;
        state.state = 'searching';
        const start = performance.now();
        try {
          const res = await pt<{ rows: Row[]; cached: boolean; partial: boolean }>('search',
            { query: q, siteId: site.id, searchId, refresh }, 'POST', signal);
          if (signal.aborted) return;
          state.count = res.rows.length;
          state.state = state.count ? 'success' : 'empty';
          state.cached = res.cached;
          state.partial = res.partial;
          rows.value.push(...res.rows);
        } catch (e) {
          if (!signal.aborted) state.state = e instanceof Error ? e.message : 'failed';
        } finally {
          state.elapsed = Math.round(performance.now() - start);
        }
      }
    }
    await Promise.all(Array.from({ length: 4 }, worker));
  }

  async function search(q: string, sites: Site[], refresh = false) {
    reset();
    controller = new AbortController();
    const signal = controller.signal;
    id = Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-');
    query.value = q;
    lastQuery.value = q;
    const startTs = Date.now();
    searchedAt.value = startTs;
    lastActiveAt.value = startTs;
    running.value = true;
    await runWorkers(q, sites, refresh, signal, id);
    if (!signal.aborted) {
      running.value = false;
      const doneTs = Date.now();
      lastActiveAt.value = doneTs;
      searchedAt.value = doneTs;
      scheduleExpiry();
    }
  }

  async function retrySites(sitesToRetry: Site[]) {
    if (!lastQuery.value || !sitesToRetry.length || running.value) return;
    clearExpiryTimer();
    const retryIds = new Set(sitesToRetry.map(s => s.id));
    rows.value = rows.value.filter(r => !retryIds.has(r.siteId));
    controller = new AbortController();
    const signal = controller.signal;
    id = Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-');
    running.value = true;
    await runWorkers(lastQuery.value, sitesToRetry, true, signal, id);
    if (!signal.aborted) {
      running.value = false;
      lastActiveAt.value = Date.now();
      scheduleExpiry();
    }
  }

  async function enrich(row: Row, locale: string) {
    const key = identify(row).key;
    const signal = controller?.signal;
    if (requested.has(key) || signal?.aborted) return;
    requested.add(key);
    try {
      const data = await pt<Media>('media', { id: row.id, locale }, 'POST', signal);
      if (!signal?.aborted) media.value[key] = data;
    } catch { /* Metadata is optional. */ }
  }

  return {
    rows,
    media,
    states,
    running,
    lastQuery,
    query,
    selectedSiteIds,
    sitesInitialized,
    sort,
    advanced,
    filters,
    addedHashes,
    lastActiveAt,
    searchedAt,
    search,
    retrySites,
    cancel,
    reset,
    enrich,
    touch,
    isExpired,
    syncOwner,
    clearFilters,
  };
});
