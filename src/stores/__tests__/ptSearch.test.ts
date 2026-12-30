import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { SEARCH_HARD_TTL_MS, SEARCH_INACTIVITY_TTL_MS, usePtSearchStore } from '../ptSearch';
import { pt, type Site } from '@/services/ptApi';

vi.mock('@/services/ptApi', () => ({ pt: vi.fn() }));
const request = vi.mocked(pt);
const sites = [{ id: 'one' }, { id: 'two' }, { id: 'three' }] as Site[];

beforeEach(() => {
  setActivePinia(createPinia());
  request.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

it('publishes immediately, isolates auth failures and discards older responses', async () => {
  let finish!: (v: unknown) => void;
  request.mockResolvedValueOnce({ rows: [{ id: 'first' }] }).mockRejectedValueOnce(new Error('auth'))
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; })).mockResolvedValueOnce({})
    .mockResolvedValueOnce({ rows: [{ id: 'new' }] });
  const store = usePtSearchStore();
  const old = store.search('old', sites);
  await Promise.resolve();
  expect(request).toHaveBeenCalledTimes(3);
  expect(store.rows[0]?.id).toBe('first');
  expect(store.states.two?.state).toBe('auth');
  expect(store.running).toBe(true);
  await store.search('new', sites.slice(0, 1));
  finish({ rows: [{ id: 'late' }] });
  await old;
  expect(store.rows.map(r => r.id)).toEqual(['new']);
});

it('expires results after inactivity TTL and respects touch up to hard TTL', async () => {
  vi.useFakeTimers();
  request.mockResolvedValue({ rows: [{ id: 'r1' }], cached: false, partial: false });
  const store = usePtSearchStore();
  await store.search('dune', sites.slice(0, 1));
  expect(store.lastQuery).toBe('dune');
  expect(store.rows).toHaveLength(1);

  // Touching before inactivity expiration extends lifetime
  vi.advanceTimersByTime(SEARCH_INACTIVITY_TTL_MS - 1000);
  expect(store.touch()).toBe(true);
  expect(store.rows).toHaveLength(1);

  // Advancing past inactivity TTL from last touch clears results
  vi.advanceTimersByTime(SEARCH_INACTIVITY_TTL_MS);
  expect(store.lastQuery).toBe('');
  expect(store.rows).toHaveLength(0);

  // Hard TTL clears results even with frequent touches
  await store.search('interstellar', sites.slice(0, 1));
  vi.advanceTimersByTime(SEARCH_INACTIVITY_TTL_MS - 1000);
  expect(store.touch()).toBe(true);
  vi.advanceTimersByTime(SEARCH_INACTIVITY_TTL_MS - 1000);
  expect(store.touch()).toBe(true);
  vi.advanceTimersByTime(SEARCH_HARD_TTL_MS);
  expect(store.lastQuery).toBe('');
  expect(store.rows).toHaveLength(0);
});

it('retries failed sites without discarding successful results', async () => {
  request
    .mockResolvedValueOnce({ rows: [{ id: 'r1', siteId: 'one' }], cached: false, partial: false })
    .mockRejectedValueOnce(new Error('timeout'));
  const store = usePtSearchStore();
  await store.search('matrix', sites.slice(0, 2));
  expect(store.states.one?.state).toBe('success');
  expect(store.states.two?.state).toBe('timeout');

  request.mockResolvedValueOnce({ rows: [{ id: 'r2', siteId: 'two' }], cached: false, partial: false });
  await store.retrySites([sites[1]!]);
  expect(store.states.two?.state).toBe('success');
  expect(store.rows.map(r => r.id)).toEqual(['r1', 'r2']);
  expect(request).toHaveBeenLastCalledWith(
    'search',
    expect.objectContaining({ query: 'matrix', siteId: 'two', refresh: true }),
    'POST',
    expect.any(Object),
  );
});
