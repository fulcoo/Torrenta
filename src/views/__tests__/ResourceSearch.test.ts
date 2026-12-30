import { createApp, nextTick } from 'vue';
import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ResourceSearch from '../ResourceSearch.vue';
import { pt, type Row, type Site } from '@/services/ptApi';
import { usePtSearchStore } from '@/stores/ptSearch';

vi.mock('@/services/ptApi', () => ({ pt: vi.fn() }));
vi.mock('@/i18n/useI18n', () => ({
  useI18n: () => ({
    t: (key: string) => `[${key}]`,
    locale: 'zh',
  }),
}));
vi.mock('@/stores/torrent', () => ({
  useTorrentStore: () => ({
    isConnected: true,
    torrents: [],
    triggerSyncLoop: vi.fn(),
  }),
}));

const flush = async () => {
  for (let i = 0; i < 6; i++) {
    await Promise.resolve();
    await nextTick();
  }
};

describe('ResourceSearch', () => {
  const mock = vi.mocked(pt);
  const sampleSites: Site[] = [
    { id: 's1', indexer: 'mteamtp', name: 'M-Team', address: 'https://kp.m-team.cc', enabled: true, interval: 2, timeout: 15, categories: {} },
    { id: 's2', indexer: 'hdsky', name: 'HDSky', address: 'https://hdsky.me', enabled: true, interval: 2, timeout: 15, categories: {} },
    { id: 's3', indexer: 'btschool', name: 'BTSchool', address: 'https://pt.btschool.club', enabled: true, interval: 2, timeout: 15, categories: {} },
  ];

  beforeEach(() => {
    mock.mockReset();
    mock.mockImplementation(async (path) => {
      if (path === 'capabilities') return { media: false };
      if (path === 'sites') return sampleSites;
      if (path === 'search') return { rows: [], cached: false, partial: false };
      throw new Error(`unexpected: ${path}`);
    });
  });

  it('renders site checkboxes without conflicting .grid wrapper and supports toggling sites and filters', async () => {
    const root = document.createElement('div');
    const app = createApp(ResourceSearch);
    app.use(createPinia());
    app.mount(root);
    await flush();

    const checkboxes = [...root.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')];
    expect(checkboxes).toHaveLength(3);
    for (const cb of checkboxes) {
      expect(cb.classList.contains('checkbox')).toBe(true);
      expect(cb.classList.contains('checkbox-xs')).toBe(true);
      expect(cb.checked).toBe(true);
      // Ensure site checkboxes are not placed inside a .grid container
      expect(cb.closest('.grid')).toBeNull();
    }

    // Toggle all sites off and back on
    const toggleAllBtn = [...root.querySelectorAll('button')].find(b => b.textContent?.trim() === '[pt.deselectAllSites]');
    expect(toggleAllBtn).toBeTruthy();
    toggleAllBtn!.click();
    await flush();
    expect(checkboxes.every(cb => !cb.checked)).toBe(true);
    expect(root.textContent).toContain('0/3');

    const selectAllBtn = [...root.querySelectorAll('button')].find(b => b.textContent?.trim() === '[pt.selectAllSites]');
    selectAllBtn!.click();
    await flush();
    expect(checkboxes.every(cb => cb.checked)).toBe(true);
    expect(root.textContent).toContain('3/3');

    // Open advanced filters panel and verify CustomSelect triggers render
    const advBtn = [...root.querySelectorAll('button')].find(b => b.textContent?.includes('[pt.advanced]'));
    expect(advBtn).toBeTruthy();
    advBtn!.click();
    await flush();
    expect(root.textContent).toContain('[pt.resetFilters]');

    // Category tabs toggle cleanly
    const movieTab = [...root.querySelectorAll('button')].find(b => b.textContent?.trim() === '[pt.movie]');
    movieTab!.click();
    await flush();
    expect(movieTab!.className).toContain('bg-primary');

    app.unmount();
  });

  it('preserves search query, results, and filters across unmount and remount', async () => {
    const sampleRow = {
      id: 'row-1',
      siteId: 's1',
      siteName: 'M-Team',
      title: 'Dune.2021.2160p.WEB-DL.HEVC',
      subtitle: '',
      originalCategoryId: '401',
      originalCategory: 'Movie',
      indexerCategory: 'Movies',
      category: 'movie',
      size: 1024 ** 3 * 10,
      publishTime: 1700000000,
      fetchedAt: 1700000000,
      seeders: 12,
      leechers: 2,
      completed: 50,
      downloadFactor: 0,
      uploadFactor: 1,
      promotionExpireTime: null,
      resolution: '2160P',
      videoCodec: 'HEVC',
      source: 'WEB-DL',
    } as Row;

    const pinia = createPinia();
    setActivePinia(pinia);
    const store = usePtSearchStore();
    mock.mockImplementation(async (path) => {
      if (path === 'capabilities') return { media: false };
      if (path === 'sites') return sampleSites;
      if (path === 'search') return { rows: [sampleRow], cached: false, partial: false };
      throw new Error(`unexpected: ${path}`);
    });

    const root1 = document.createElement('div');
    const app1 = createApp(ResourceSearch);
    app1.use(pinia);
    app1.mount(root1);
    await flush();

    // Perform a search and set a filter
    await store.search('Dune', sampleSites.slice(0, 1));
    store.filters.category = 'movie';
    await flush();

    expect(root1.textContent).toContain('Dune.2021.2160p.WEB-DL.HEVC');
    app1.unmount();

    // After unmount, store retains query, rows, and filters
    expect(store.lastQuery).toBe('Dune');
    expect(store.rows).toHaveLength(1);
    expect(store.filters.category).toBe('movie');

    // Remounting shows the preserved results immediately
    const root2 = document.createElement('div');
    const app2 = createApp(ResourceSearch);
    app2.use(pinia);
    app2.mount(root2);
    await flush();

    expect(root2.textContent).toContain('Dune.2021.2160p.WEB-DL.HEVC');
    const input = root2.querySelector<HTMLInputElement>('input[type="text"], input:not([type])');
    expect(input?.value).toBe('Dune');

    app2.unmount();
    store.reset();
  });

  it('auto-syncs when local sites are empty and Jackett is configured, and includes game tab', async () => {
    mock.mockImplementation(async (path) => {
      if (path === 'capabilities') return { media: false, configured: true };
      if (path === 'sites') return [];
      if (path === 'jackett/sync') {
        return { total: 1, created: 1, updated: 0, skipped: 0, missing: 0, failed: [], sites: [sampleSites[0]!] };
      }
      throw new Error(`unexpected: ${path}`);
    });

    const root = document.createElement('div');
    const app = createApp(ResourceSearch);
    app.use(createPinia());
    app.mount(root);
    await flush();

    expect(mock).toHaveBeenCalledWith('jackett/sync', {});
    expect(root.textContent).toContain('M-Team');
    expect(root.textContent).toContain('[pt.game]');
    app.unmount();
  });

  it('collapses site selector when more than 6 indexers exist and supports retry failed summary', async () => {
    const manySites: Site[] = Array.from({ length: 8 }, (_, i) => ({
      id: `s${i + 1}`,
      indexer: `idx${i + 1}`,
      name: `Indexer ${i + 1}`,
      address: '',
      type: i < 4 ? 'private' : 'public',
      enabled: true,
      interval: 2,
      timeout: 15,
      categories: {},
    }));
    const pinia = createPinia();
    setActivePinia(pinia);
    const store = usePtSearchStore();

    mock.mockImplementation(async (path, body) => {
      if (path === 'capabilities') return { media: false, configured: true };
      if (path === 'sites') return manySites;
      if (path === 'search') {
        const sid = (body as { siteId: string }).siteId;
        if (sid === 's2') throw new Error('timeout');
        return {
          rows: sid === 's5' ? [{
            id: 'mag-1', siteId: 's5', siteName: 'Indexer 5', siteType: 'public', downloadType: 'magnet',
            title: 'Public.Release', subtitle: '', originalCategoryId: null, originalCategory: null,
            indexerCategory: 'PC/Games', category: 'game', size: 1024, publishTime: 1700000000, fetchedAt: 1700000000,
            seeders: 5, leechers: 1, completed: 10, downloadFactor: null, uploadFactor: null, promotionExpireTime: null,
            resolution: null, videoCodec: null, source: null,
          } as Row] : [],
          cached: false,
          partial: false,
        };
      }
      throw new Error(`unexpected: ${path}`);
    });

    const root = document.createElement('div');
    const app = createApp(ResourceSearch);
    app.use(pinia);
    app.mount(root);
    await flush();

    // Compact mode hides individual checkboxes until expanded
    expect(root.querySelectorAll('input[type="checkbox"]')).toHaveLength(0);
    const expandBtn = [...root.querySelectorAll('button')].find(b => b.textContent?.includes('[pt.expandSites]'));
    expect(expandBtn).toBeTruthy();
    expandBtn!.click();
    await flush();
    expect(root.querySelectorAll('input[type="checkbox"]')).toHaveLength(8);

    // Search shows magnet badge, public promotion, and retry failed button
    await store.search('Public', manySites);
    await flush();
    expect(root.textContent).toContain('[pt.magnet]');
    expect(root.textContent).toContain('[pt.public]');
    const retryBtn = [...root.querySelectorAll('button')].find(b => b.textContent?.includes('[pt.retryFailed]'));
    expect(retryBtn).toBeTruthy();

    app.unmount();
    store.reset();
  });
});
