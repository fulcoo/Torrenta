import { describe, it, expect, beforeEach, vi } from 'vitest';
import { setActivePinia, createPinia } from 'pinia';
import { useTorrentStore } from '../torrent';
import { useAppStore } from '../app';
import { DownloaderFactory } from '@/services/adapters/factory';
import { QBittorrentAdapter } from '@/services/adapters/qbittorrent';
import { safeStorage } from '@/utils/storage';

describe('torrentStore', () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    vi.restoreAllMocks();
  });

  it('should initialize with default states', () => {
    const store = useTorrentStore();
    expect(store.torrents).toEqual([]);
    expect(store.globalState).toBeNull();
    expect(store.isPollingActive).toBe(false);
    expect(store.isConnected).toBe(false);
    expect(store.searchQuery).toBe('');
    expect(store.categories).toEqual([]);
    expect(store.customTags).toEqual([]);
  });

  it('retains the last snapshot during outages and resets the grace period after recovery', async () => {
    vi.useFakeTimers();
    const store = useTorrentStore();
    const driver = new QBittorrentAdapter();
    vi.spyOn(DownloaderFactory, 'create').mockReturnValue(driver);
    vi.spyOn(driver, 'connect').mockResolvedValue(true);
    const list = vi.spyOn(driver, 'getTorrents').mockResolvedValue([{ id: 'one' } as any]);
    vi.spyOn(driver, 'getGlobalState').mockResolvedValue({ allTorrentsCount: 0 } as any);
    vi.spyOn(driver, 'getTags').mockResolvedValue(['work']);
    const cats = vi.spyOn(driver, 'getCategories').mockResolvedValue({ Books: { savePath: '' } });
    try {
      await store.bootClient();
      await vi.advanceTimersByTimeAsync(0);
      let finishOldPoll!: () => void;
      list.mockReturnValueOnce(new Promise(resolve => {
        finishOldPoll = () => resolve([]);
      }));
      await vi.advanceTimersByTimeAsync(2500);
      store.triggerSyncLoop();
      await vi.advanceTimersByTimeAsync(0);
      finishOldPoll();
      await vi.advanceTimersByTimeAsync(0);
      expect(store.torrents[0]?.id).toBe('one');
      list.mockRejectedValue(new Error('offline'));
      cats.mockRejectedValue(new Error('offline'));
      await vi.advanceTimersByTimeAsync(30_000);
      expect(store.isConnected).toBe(true);
      expect(store.isReconnecting).toBe(true);
      expect(store.torrents[0]?.id).toBe('one');
      list.mockResolvedValueOnce([]);
      await vi.advanceTimersByTimeAsync(2500);
      expect(store.isReconnecting).toBe(false);
      expect(store.torrents).toEqual([]);
      expect(store.categories).toContain('Books');
      await vi.advanceTimersByTimeAsync(5000);
      expect(store.isConnected).toBe(true);
      await vi.advanceTimersByTimeAsync(30_000);
      expect(store.isConnected).toBe(false);
      list.mockResolvedValue([]);
      await vi.advanceTimersByTimeAsync(2500);
      expect(store.isConnected).toBe(true);
    } finally {
      store.stopSyncLoop();
      vi.useRealTimers();
    }
  });

  it('keeps confirmed run states and category paths when commands fail', async () => {
    const driver = new QBittorrentAdapter();
    vi.spyOn(DownloaderFactory, 'create').mockReturnValue(driver);
    vi.spyOn(driver, 'connect').mockResolvedValue(true);
    vi.spyOn(driver, 'getTorrents').mockReturnValue(new Promise(() => {}));
    vi.spyOn(driver, 'getGlobalState').mockReturnValue(new Promise(() => {}));
    vi.spyOn(driver, 'getTags').mockResolvedValue([]);
    vi.spyOn(driver, 'getCategories').mockResolvedValue({});
    vi.spyOn(driver, 'pauseTorrents').mockResolvedValueOnce(false).mockResolvedValue(true);
    vi.spyOn(driver, 'resumeTorrents').mockRejectedValueOnce(Error('offline')).mockResolvedValue(true);
    const edit = vi.spyOn(driver, 'editCategory').mockResolvedValue(false);
    const store = useTorrentStore();
    await store.bootClient();
    store.stopSyncLoop();
    store.torrents = [{ id: '1', status: 'downloading', rawState: 'downloading', progress: 50 } as any];
    expect(await store.pauseTorrents(['all'])).toBe(false);
    expect(store.torrents[0]).toMatchObject({ status: 'downloading', rawState: 'downloading' });
    expect(await store.pauseTorrents(['1'])).toBe(true);
    expect(await store.resumeTorrents(['1'])).toBe(false);
    expect(store.torrents[0]).toMatchObject({ status: 'paused', rawState: 'stoppedDL' });
    expect(await store.resumeTorrents(['all'])).toBe(true);
    expect(store.torrents[0].status).toBe('downloading');

    const app = useAppStore();
    app.addCategory('Movies', '/one');
    app.addPathToCategory('Movies', '/two');
    expect(await store.updateCategoryPath('Movies', '/one', 'remove')).toBe(false);
    expect(edit).toHaveBeenCalledWith('Movies', '/two');
    expect(await store.updateCategoryPath('Movies', '/three', 'add')).toBe(false);
    expect(app.categoryConfigs[0].paths).toEqual(['/one', '/two']);
    edit.mockResolvedValue(true);
    expect(await store.updateCategoryPath('Movies', '/one', 'remove')).toBe(true);
    expect(await store.updateCategoryPath('Movies', '/three', 'add')).toBe(true);
    expect(app.categoryConfigs[0].paths).toEqual(['/two', '/three']);
    app.$dispose();
  });

  it('should manage custom categories', () => {
    const store = useTorrentStore();

    store.addCustomCategory('ISO');
    expect(store.categories).toContain('ISO');
    expect(safeStorage.getJSON('torrenta_custom_categories', [])).toEqual(['ISO']);

    // Ignore duplicates
    store.addCustomCategory('ISO');
    expect(store.categories).toContain('ISO');

    store.removeCustomCategory('ISO');
    expect(store.categories).not.toContain('ISO');
    expect(safeStorage.getJSON('torrenta_custom_categories', [])).toEqual([]);
  });

  it('should manage custom tags', () => {
    const store = useTorrentStore();

    store.addCustomTag('VIP');
    expect(store.customTags).toEqual(['VIP']);
    expect(safeStorage.getJSON('torrenta_custom_tags', [])).toEqual(['VIP']);

    // Ignore duplicates
    store.addCustomTag('VIP');
    expect(store.customTags).toEqual(['VIP']);

    store.removeCustomTag('VIP');
    expect(store.customTags).toEqual([]);
    expect(safeStorage.getJSON('torrenta_custom_tags', [])).toEqual([]);
  });

  it('should compute combined categories', () => {
    const appStore = useAppStore();
    const store = useTorrentStore();

    // 1. Categories from active torrents
    (store as any).torrents = [
      { id: '1', category: 'ActiveCategory' }
    ];

    // 2. Add custom category
    store.addCustomCategory('CustomCategory');

    // 3. Add appStore category
    appStore.addCategory('AppCategory');

    expect(store.categories.sort()).toEqual(['ActiveCategory', 'AppCategory', 'CustomCategory'].sort());
  });

  it('should boot client in simulation mode', async () => {
    // Enable simulation mode in appStore
    const appStore = useAppStore();
    appStore.setSimulationMode(true);
    appStore.setSimulatedCount(3);

    const store = useTorrentStore();

    // Mock window.fetch for auto login checking (which might run even in simulation on boot)
    // Actually, in simulationMode, bootClient returns early and does not call fetch.
    const success = await store.bootClient();

    expect(success).toBe(true);
    expect(store.isConnected).toBe(true);
    expect(store.isPollingActive).toBe(true);
  });

  it('should compute unique torrent save paths sorted by count and path', () => {
    const store = useTorrentStore();
    (store as any).torrents = [
      { id: '1', savepath: '/downloads/movies' },
      { id: '2', savepath: '/downloads/movies/' },
      { id: '3', savepath: '/downloads/tv' },
      { id: '4', savepath: '' },
    ];

    expect(store.torrentSavePaths).toEqual([
      { path: '/downloads/movies', count: 2 },
      { path: '/downloads/tv', count: 1 },
    ]);
  });

  it('should set torrents category in simulation mode', async () => {
    const appStore = useAppStore();
    appStore.setSimulationMode(true);
    appStore.setSimulatedCount(3);
    const store = useTorrentStore();
    await store.bootClient();

    const targetId = store.torrents[0].id;
    const res = await store.setTorrentsCategory([targetId], 'NewCat');
    expect(res).toBe(true);
    expect(store.torrents.find((t) => t.id === targetId)?.category).toBe('NewCat');
  });

  it('should use defaultCategory when adding torrents without category specified', async () => {
    const appStore = useAppStore();
    appStore.setSimulationMode(true);
    appStore.setDefaultCategory('DefaultMovies');

    const store = useTorrentStore();
    await store.addTorrents({ urls: 'https://example.com/test.torrent' });

    expect(store.torrents[0].category).toBe('DefaultMovies');
  });

  it('should support createCategory with savePath and editCategory', async () => {
    const appStore = useAppStore();
    appStore.setSimulationMode(true);

    const store = useTorrentStore();
    const created = await store.createCategory('Anime', '/downloads/anime');
    expect(created).toBe(true);

    const cat = appStore.categoryConfigs.find((c) => c.name === 'Anime');
    expect(cat).toBeDefined();
    expect(cat?.paths).toContain('/downloads/anime');

    const edited = await store.editCategory('Anime', '/downloads/anime_new');
    expect(edited).toBe(true);
  });

  it('should save trackers in simulation mode for single and multiple torrents', async () => {
    const appStore = useAppStore();
    appStore.setSimulationMode(true);
    appStore.setSimulatedCount(2);

    const store = useTorrentStore();
    await store.bootClient();

    const ids = store.torrents.map((t) => t.id);
    expect(ids.length).toBeGreaterThanOrEqual(2);

    // Single torrent overwrite
    const singleSuccess = await store.saveTorrentTrackers([ids[0]], [
      { url: 'http://tracker1.com/announce', tier: 0 },
      { url: 'http://tracker2.com/announce', tier: 1 },
    ]);
    expect(singleSuccess).toBe(true);
    const trackersSingle = await store.getTorrentTrackers(ids[0]);
    expect(trackersSingle).toHaveLength(2);

    await store.saveTorrentTrackers([ids[0]], [{ url: 'https://extra', tier: 0 }], 'append');
    expect(await store.getTorrentTrackers(ids[0])).toEqual([...trackersSingle, { url: 'https://extra', tier: 2 }]);

    // Multi torrent append
    const multiSuccess = await store.saveTorrentTrackers(
      [ids[0], ids[1]],
      [{ url: 'http://tracker3.com/announce', tier: 0 }],
      'append'
    );
    expect(multiSuccess).toBe(true);
  });
});

describe('tracker persistence', () => {
  const original = [{ url: 'https://a', tier: 0 }, { url: 'https://b', tier: 1 }];
  const added = { url: 'https://c', tier: 0 };
  async function setup() {
    localStorage.clear();
    setActivePinia(createPinia());
    vi.restoreAllMocks();
    const driver = new QBittorrentAdapter();
    vi.spyOn(DownloaderFactory, 'create').mockReturnValue(driver);
    vi.spyOn(driver, 'connect').mockResolvedValue(true);
    vi.spyOn(driver, 'getTorrents').mockResolvedValue([]);
    vi.spyOn(driver, 'getGlobalState').mockReturnValue(new Promise(() => {}));
    vi.spyOn(driver, 'getTags').mockResolvedValue([]);
    vi.spyOn(driver, 'getCategories').mockResolvedValue({});
    const get = vi.spyOn(driver, 'getTorrentTrackers').mockResolvedValue(original);
    const remove = vi.spyOn(driver, 'removeTorrentTrackers').mockResolvedValue(true);
    const add = vi.spyOn(driver, 'addTorrentTrackers').mockResolvedValue(true);
    const store = useTorrentStore();
    await store.bootClient();
    store.stopSyncLoop();
    return { store, get, remove, add };
  }

  it('appends only new URLs to a single torrent without deleting existing trackers', async () => {
    const { store, remove, add } = await setup();
    expect(await store.saveTorrentTrackers(['id'], [...original, added, added], 'append')).toBe(true);
    expect(remove).not.toHaveBeenCalled();
    expect(add).toHaveBeenCalledExactlyOnceWith('id', added.url);
    store.stopSyncLoop();
  });

  it('never writes after a failed read', async () => {
    const { store, get, remove, add } = await setup();
    get.mockRejectedValueOnce(new Error('offline'));
    expect(await store.saveTorrentTrackers(['id'], [added])).toBe(false);
    expect(remove).not.toHaveBeenCalled();
    expect(add).not.toHaveBeenCalled();
  });

  it('stops if removal fails', async () => {
    const { store, remove, add } = await setup();
    remove.mockResolvedValue(false);
    expect(await store.saveTorrentTrackers(['id'], [added])).toBe(false);
    expect(add).not.toHaveBeenCalled();
  });

  it.each([true, false])('restores the original tiers after failed add (rollback %s)', async restored => {
    const { store, add } = await setup();
    const error = vi.spyOn(console, 'error').mockImplementation(() => {});
    add.mockResolvedValueOnce(false).mockResolvedValueOnce(restored);
    expect(await store.saveTorrentTrackers(['id'], [added])).toBe(false);
    expect(add).toHaveBeenLastCalledWith('id', 'https://a\n\nhttps://b');
    expect(store.trackerRollbackFailed).toBe(!restored);
    expect(error.mock.calls.length).toBe(restored ? 0 : 1);
    vi.restoreAllMocks();
  });
});
