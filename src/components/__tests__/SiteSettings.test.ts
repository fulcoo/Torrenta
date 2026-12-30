import { createApp, nextTick } from 'vue';
import { createPinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import SiteSettings from '../pt/SiteSettings.vue';
import { pt, type Site } from '@/services/ptApi';

vi.mock('@/services/ptApi', () => ({ pt: vi.fn() }));
vi.mock('@/i18n/useI18n', () => ({
  useI18n: () => ({
    t: (key: string, params?: Record<string, string | number>) =>
      params ? `${key}:${JSON.stringify(params)}` : key,
  }),
}));

const flush = async () => {
  for (let i = 0; i < 6; i++) {
    await Promise.resolve();
    await nextTick();
  }
};

describe('SiteSettings', () => {
  const mock = vi.mocked(pt);

  beforeEach(() => {
    mock.mockReset();
    vi.stubGlobal('confirm', vi.fn(() => true));
  });

  it('syncs all Jackett indexers atomically without hardcoded four-site presets and displays type/missing badges', async () => {
    const initialSites: Site[] = [
      {
        id: 'existing-hdsky',
        indexer: 'hdsky',
        name: 'HDSky Custom',
        address: 'https://hdsky.me',
        type: 'private',
        enabled: true,
        interval: 2,
        timeout: 15,
        categories: {},
      },
    ];
    const syncedSites: Site[] = [
      { ...initialSites[0]! },
      {
        id: 'new-nyaa',
        indexer: 'nyaasi',
        name: 'Nyaa',
        address: 'https://nyaa.si',
        type: 'public',
        enabled: true,
        interval: 2,
        timeout: 15,
        categories: {},
      },
      {
        id: 'old-dead',
        indexer: 'deadtracker',
        name: 'DeadTracker',
        address: '',
        type: 'private',
        missingInJackett: true,
        enabled: true,
        interval: 2,
        timeout: 15,
        categories: {},
      },
    ];

    mock.mockImplementation(async (path, body, method) => {
      const verb = method || (body ? 'POST' : 'GET');
      if (path === 'integrations' && verb === 'GET') {
        return { version: 'v1', url: 'http://192.168.5.2:9117', hasKey: true, hasTmdb: false, fixed: false, managed: false, proxy: false };
      }
      if (path === 'sites' && verb === 'GET') {
        return initialSites;
      }
      if (path === 'jackett/sync' && verb === 'POST') {
        return {
          total: 2,
          created: 1,
          updated: 0,
          skipped: 1,
          missing: 1,
          failed: [],
          sites: syncedSites,
        };
      }
      if (path === 'sites/bulk' && verb === 'POST') {
        return {
          ok: true,
          affected: 1,
          sites: syncedSites.filter(s => s.id !== 'old-dead'),
        };
      }
      throw new Error(`unexpected call: ${verb} ${path}`);
    });

    const root = document.createElement('div');
    const app = createApp(SiteSettings);
    app.use(createPinia());
    app.mount(root);
    await flush();

    // No hardcoded preset buttons exist anymore
    const initialButtons = [...root.querySelectorAll('button')].map(b => b.textContent?.trim());
    expect(initialButtons).not.toContain('M-Team');
    expect(initialButtons).not.toContain('HaiDan');
    expect(initialButtons).toContain('pt.customJackett');

    const syncBtn = [...root.querySelectorAll('button')].find(b => b.textContent?.includes('pt.sync'));
    expect(syncBtn).toBeTruthy();
    syncBtn!.click();
    await flush();

    expect(mock).toHaveBeenCalledWith('jackett/sync', {});
    expect(root.querySelector('[role="status"]')?.textContent).toContain('pt.syncWithMissing');
    expect(root.querySelectorAll('article')).toHaveLength(3);
    expect(root.textContent).toContain('pt.public');
    expect(root.textContent).toContain('pt.missingInJackett');

    // Clean up removed sites via bulk action
    const cleanupBtn = [...root.querySelectorAll('button')].find(b => b.textContent?.includes('pt.cleanupMissing'));
    expect(cleanupBtn).toBeTruthy();
    cleanupBtn!.click();
    await flush();
    expect(mock).toHaveBeenCalledWith('sites/bulk', { action: 'delete', ids: ['old-dead'] });
    expect(root.querySelectorAll('article')).toHaveLength(2);

    app.unmount();
  });

  it('suggests custom category labels for any arbitrary indexer on test connection', async () => {
    const customSite: Site = {
      id: 'site-aud',
      indexer: 'audiences',
      name: 'Audiences',
      address: 'https://audiences.me',
      type: 'private',
      enabled: true,
      interval: 2,
      timeout: 15,
      categories: {},
    };
    mock.mockImplementation(async (path, body, method) => {
      const verb = method || (body ? 'POST' : 'GET');
      if (path === 'integrations' && verb === 'GET') {
        return { version: 'v1', url: 'http://jackett:9117', hasKey: true, hasTmdb: false, fixed: false, managed: false, proxy: false };
      }
      if (path === 'sites' && verb === 'GET') return [customSite];
      if (path === 'sites/site-aud/test' && verb === 'POST') {
        return { ok: true, categories: { '2000': 'Movies', '100401': 'Movies/HD' } };
      }
      throw new Error(`unexpected call: ${verb} ${path}`);
    });

    const root = document.createElement('div');
    const app = createApp(SiteSettings);
    app.use(createPinia());
    app.mount(root);
    await flush();

    const articleTestBtn = [...root.querySelectorAll<HTMLButtonElement>('article button')].find(b => b.textContent?.includes('pt.test'));
    articleTestBtn!.click();
    await flush();

    expect(root.textContent).toContain('401=Movies/HD');
    app.unmount();
  });
});
