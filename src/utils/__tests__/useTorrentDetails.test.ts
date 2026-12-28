import { expect, it, vi } from 'vitest';
import { effectScope, ref } from 'vue';
import { useTorrentDetails } from '../useTorrentDetails';
import type { TorrentProperties } from '@/models/torrent';

it('discards stale details, preserves the last response on failure and stops on close', async () => {
  vi.useFakeTimers();
  const scope = effectScope();
  try {
    const id = ref<string | undefined>('a');
    let release!: (result: TorrentProperties) => void;
    const get = vi.fn().mockReturnValueOnce(new Promise(resolve => { release = resolve; }))
      .mockResolvedValueOnce({ save_path: '/b' }).mockResolvedValue(null);
    const details = scope.run(() => useTorrentDetails(() => id.value, get))!;
    id.value = 'b';
    await vi.advanceTimersByTimeAsync(1);
    release({ save_path: '/a' } as TorrentProperties);
    await vi.advanceTimersByTimeAsync(2000);
    expect(details.value?.save_path).toBe('/b');
    expect(get.mock.calls).toEqual([['a'], ['b'], ['b']]);
    id.value = undefined;
    await vi.advanceTimersByTimeAsync(5000);
    expect(get).toHaveBeenCalledTimes(3);
    expect(details.value).toBeNull();
  } finally {
    scope.stop();
    vi.useRealTimers();
  }
});
