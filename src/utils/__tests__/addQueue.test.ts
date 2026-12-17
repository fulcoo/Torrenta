import { expect, it, vi } from 'vitest';
import { useAddQueue, splitDuplicates, submitBatch } from '../addQueue';

vi.mock('../torrentParser', () => ({
  parseTorrentFile: async (buffer: ArrayBuffer) => ({ infoHash: String(buffer.byteLength) }),
}));

function deferredFile(name: string) {
  let finish!: (data: ArrayBuffer) => void;
  const buffer = new Promise<ArrayBuffer>(resolve => { finish = resolve; });
  const file = new File([], name);
  file.arrayBuffer = () => buffer;
  return { file, finish };
}

it('keeps hashes attached to files when parsing finishes out of order', async () => {
  const queue = useAddQueue();
  const a = deferredFile('A'), b = deferredFile('B');
  const first = queue.enqueue(a.file), second = queue.enqueue(b.file);
  b.finish(new ArrayBuffer(2));
  await second;
  expect(queue.pending.value).toBe(true);
  a.finish(new ArrayBuffer(1));
  await first;
  expect(queue.pending.value).toBe(false);
  expect(queue.entries.value.map(e => [e.file.name, e.parsed?.infoHash])).toEqual([['A', '1'], ['B', '2']]);
});

it('ignores late results after a file is removed', async () => {
  const queue = useAddQueue();
  const a = deferredFile('A');
  const first = queue.enqueue(a.file);
  queue.entries.value.splice(0, 1);
  a.finish(new ArrayBuffer(1));
  await first;
  expect(queue.parsedTorrents.value).toEqual([]);
  expect(queue.pending.value).toBe(false);
});

it('retains new and unknown hashes alongside duplicates', () => {
  const { fresh, duplicates } = splitDuplicates([{ infoHash: 'ABC' }, { infoHash: 'x' }, {}], new Set(['abc']));
  expect(duplicates).toEqual([{ infoHash: 'ABC' }]);
  expect(fresh).toEqual([{ infoHash: 'x' }, {}]);
});

it('adds the fresh batch even with merging disabled', async () => {
  const add = vi.fn().mockResolvedValue(true);
  const merge = vi.fn();
  expect(await submitBatch(['new'], ['duplicate'], false, add, merge)).toBe(true);
  expect(add).toHaveBeenCalledWith(['new']);
  expect(merge).not.toHaveBeenCalled();
});

it('reports a failed merge while submitting fresh items', async () => {
  const add = vi.fn().mockResolvedValue(true);
  const merge = vi.fn().mockResolvedValue(false);
  expect(await submitBatch(['new'], ['duplicate'], true, add, merge)).toBe(false);
  expect(add).toHaveBeenCalledWith(['new']);
  expect(merge).toHaveBeenCalledWith(['duplicate']);
});
