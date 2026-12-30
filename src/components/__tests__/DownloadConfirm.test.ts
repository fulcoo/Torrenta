import { createApp, nextTick } from 'vue';
import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, expect, it, vi } from 'vitest';
import DownloadConfirm from '../pt/DownloadConfirm.vue';
import { pt, type Row } from '@/services/ptApi';
import { useAppStore } from '@/stores/app';

vi.mock('@/services/ptApi', () => ({ pt: vi.fn() }));
vi.mock('@/stores/torrent', () => ({ useTorrentStore: () => ({ triggerSyncLoop: vi.fn() }) }));
vi.mock('@/i18n/useI18n', () => ({ useI18n: () => ({ t: (s: string) => s }) }));

const flush = async () => {
  for (let i = 0; i < 6; i++) {
    await Promise.resolve();
    await nextTick();
  }
};

beforeEach(() => {
  vi.mocked(pt).mockReset();
});

it('waits for confirmation, submits the matched row and leaves the ambiguous row open', async () => {
  const mock = vi.mocked(pt);
  mock.mockResolvedValueOnce({
    planId: 'p',
    categories: { movie: '/films' },
    items: [
      { id: 'a', matchedCategory: 'movie' },
      { id: 'b', matchedCategory: null },
    ],
  }).mockResolvedValueOnce({ status: 'added', hash: 'x' });

  const pinia = createPinia();
  setActivePinia(pinia);
  const appStore = useAppStore();
  appStore.defaultCategory = '';

  const onClose = vi.fn();
  const onDone = vi.fn();
  const app = createApp(DownloadConfirm, {
    rows: [{ id: 'a' }, { id: 'b' }] as Row[],
    onClose,
    onDone,
  });
  app.use(pinia);
  const root = document.createElement('div');
  app.mount(root);
  await flush();

  expect(mock).toHaveBeenCalledTimes(1);
  expect(root.textContent).toContain('pt.choose');
  expect(root.textContent).toContain('/films');
  expect(root.textContent).not.toContain('dashboard.noPathConfigured');
  expect(root.textContent).toContain('pt.selectCategoryFirst');

  const confirmBtn = root.querySelector<HTMLButtonElement>('.modal-action .btn-primary')!;
  expect(confirmBtn.className).toContain('shadow-primary/20');
  confirmBtn.click();
  await flush();

  expect(mock).toHaveBeenCalledWith('downloads/confirm', expect.objectContaining({ id: 'a', category: 'movie', savepath: '/films' }));
  expect(mock).toHaveBeenCalledTimes(2);
  // Row b is still unselected, so modal stays open and confirm button loses glow while disabled
  expect(onClose).not.toHaveBeenCalled();
  expect(onDone).not.toHaveBeenCalled();
  expect(confirmBtn.disabled).toBe(true);
  expect(confirmBtn.className).not.toContain('shadow-primary/20');
  expect(confirmBtn.className).toContain('shadow-none');
  app.unmount();
});

it('auto-closes and emits done when all items succeed cleanly, honoring defaultCategory and trailing slashes', async () => {
  const mock = vi.mocked(pt);
  mock.mockResolvedValueOnce({
    planId: 'p2',
    categories: { movies: '/downloads/movies/' },
    items: [{ id: 'c', matchedCategory: null }],
  }).mockResolvedValueOnce({
    status: 'added',
    hash: 'abc123',
    category: 'movies',
    path: '/downloads/movies',
  });

  const pinia = createPinia();
  setActivePinia(pinia);
  const appStore = useAppStore();
  appStore.defaultCategory = 'movies';
  appStore.autoTMM = false;

  const onClose = vi.fn();
  const onDone = vi.fn();
  const app = createApp(DownloadConfirm, {
    rows: [{ id: 'c', title: 'Sample', siteName: 'BTSchool', indexerCategory: '电影/Movies', originalCategory: null, fetchedAt: 1700000000 }] as Row[],
    onClose,
    onDone,
  });
  app.use(pinia);
  const root = document.createElement('div');
  app.mount(root);
  await flush();

  expect(root.textContent).not.toContain('pt.choose');
  expect(root.textContent).toContain('电影/Movies');
  expect(root.textContent).toContain('/downloads/movies/');

  root.querySelector<HTMLButtonElement>('.modal-action .btn-primary')!.click();
  await flush();
  expect(mock).toHaveBeenCalledWith('downloads/confirm', expect.objectContaining({ id: 'c', category: 'movies', savepath: '/downloads/movies/' }));
  expect(root.textContent).not.toContain('pt.pathChanged');
  expect(onDone).toHaveBeenCalledWith({ added: 1, duplicate: 0 });
  expect(onClose).toHaveBeenCalledTimes(1);
  app.unmount();
});

it('shows retry button when download times out and keeps modal open without glow on disabled confirm', async () => {
  const mock = vi.mocked(pt);
  mock.mockResolvedValueOnce({
    planId: 'p3',
    categories: { movie: '/films' },
    items: [{ id: 'd', matchedCategory: 'movie' }],
  }).mockRejectedValueOnce(new Error('timeout'));

  const pinia = createPinia();
  setActivePinia(pinia);
  const onClose = vi.fn();
  const app = createApp(DownloadConfirm, {
    rows: [{ id: 'd', title: 'Slow', siteName: 'M-Team', fetchedAt: 1700000000 }] as Row[],
    onClose,
  });
  app.use(pinia);
  const root = document.createElement('div');
  app.mount(root);
  await flush();

  const confirmBtn = root.querySelector<HTMLButtonElement>('.modal-action .btn-primary')!;
  confirmBtn.click();
  await flush();

  expect(onClose).not.toHaveBeenCalled();
  expect(root.textContent).toContain('pt.timeout');
  expect(root.textContent).toContain('pt.retry');
  expect(confirmBtn.disabled).toBe(true);
  expect(confirmBtn.className).not.toContain('shadow-primary/20');
  app.unmount();
});

it('renders public and magnet badges for public magnet releases', async () => {
  const mock = vi.mocked(pt);
  mock.mockResolvedValueOnce({
    planId: 'p-mag',
    categories: { game: '/games' },
    items: [{ id: 'm1', matchedCategory: 'game' }],
  });

  const pinia = createPinia();
  setActivePinia(pinia);
  const app = createApp(DownloadConfirm, {
    rows: [{
      id: 'm1',
      title: 'Public Game',
      siteName: 'Nyaa',
      siteType: 'public',
      downloadType: 'magnet',
      category: 'game',
      downloadFactor: null,
      uploadFactor: null,
      fetchedAt: 1700000000,
    }] as Row[],
  });
  app.use(pinia);
  const root = document.createElement('div');
  app.mount(root);
  await flush();

  expect(root.textContent).toContain('pt.public');
  expect(root.textContent).toContain('pt.magnet');
  app.unmount();
});
