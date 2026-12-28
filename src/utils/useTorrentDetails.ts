import { shallowRef, watch } from 'vue';
import type { TorrentProperties } from '@/models/torrent';

export function useTorrentDetails(
  selectedId: () => string | undefined,
  fetchDetails: (id: string) => Promise<TorrentProperties | null>,
) {
  const details = shallowRef<TorrentProperties | null>(null);
  watch(selectedId, (id, _, onCleanup) => {
    details.value = null;
    if (!id) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    onCleanup(() => {
      active = false;
      clearTimeout(timer);
    });
    async function poll(hash: string) {
      try {
        const result = await fetchDetails(hash);
        if (active && result) details.value = result;
      } catch (error) {
        console.warn('Failed to refresh torrent details', error);
      } finally {
        if (active) timer = setTimeout(() => poll(hash), 2000);
      }
    }
    void poll(id);
  }, { immediate: true, flush: 'sync' });
  return details;
}
