import { computed, reactive, ref } from 'vue';
import { parseTorrentFile, type ParsedTorrent } from './torrentParser';

export function useAddQueue() {
  const entries = ref<{ file: File; parsed?: ParsedTorrent }[]>([]);
  const selectedFiles = computed(() => entries.value.map(entry => entry.file));
  const parsedTorrents = computed(() => entries.value.map(entry => entry.parsed));
  const pending = computed(() => parsedTorrents.value.some(item => !item));

  async function enqueue(file: File) {
    // A late completion only updates its own entry, even after removal or reset.
    const entry = reactive<{ file: File; parsed?: ParsedTorrent }>({ file });
    entries.value.push(entry);
    try {
      entry.parsed = await parseTorrentFile(await file.arrayBuffer());
    } catch {
      entry.parsed = { name: file.name, files: [], totalSize: file.size };
    }
  }

  return { entries, selectedFiles, parsedTorrents, pending, enqueue };
}

export function splitDuplicates<T extends { infoHash?: string }>(items: T[], hashes: Set<string>) {
  const duplicates: T[] = [];
  const fresh: T[] = [];
  for (const item of items) {
    const duplicate = item.infoHash && hashes.has(item.infoHash.toLowerCase());
    (duplicate ? duplicates : fresh).push(item);
  }
  return { duplicates, fresh };
}

export async function submitBatch<T>(
  fresh: T[], duplicates: T[], shouldMerge: boolean,
  add: (items: T[]) => Promise<boolean>,
  merge: (items: T[]) => Promise<boolean>,
) {
  // A failed merge must not suppress unrelated new downloads.
  const added = !fresh.length || await add(fresh);
  const merged = !shouldMerge || !duplicates.length || await merge(duplicates);
  return added && merged;
}
