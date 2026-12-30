import type { Media, Row } from '@/services/ptApi';

export function promotion(r: Row, now: number) {
  if (r.promotionExpireTime && r.promotionExpireTime <= now) return 'expired';
  if (r.downloadFactor == null || r.uploadFactor == null) {
    return r.siteType === 'public' ? 'public' : 'unknown';
  }
  const labels: Record<string,string> = {
    '1/1':'normal', '0/1':'Free', '0/2':'2×Free', '0.5/1':'50%', '0.3/1':'30%', '1/2':'2×↑', '0.5/2':'2×50%'
  };
  return labels[r.downloadFactor + '/' + r.uploadFactor] || 'otherPromo';
}

export function sizeLabel(n: number | null) {
  if (n == null) return '—';
  const i = Math.max(0, Math.min(4, Math.floor(Math.log2(n || 1) / 10)));
  return (n / 1024 ** i).toFixed(i ? 2 : 0) + ' ' + ['B','KiB','MiB','GiB','TiB'][i];
}

export function identify(r: Row) {
  const text = r.title.replace(/[._]/g, ' ').trim();
  const years = Array.from(text.matchAll(/(?:^|[\s([（【])((?:19|20)\d{2})(?!\d)/g));
  const year = years.find(m=>(m.index ?? 0)>0)?.[1];
  const title = text.slice(0, years.find(m=>(m.index ?? 0)>0)?.index ?? text.length).split(/\b(?:S\d{1,3}(?:E\d+)?|(?:2160|1080|720)[pi]|WEB[- ]?DL|BluRay)\b|第.{1,3}[季集]/i)[0]!
    .replace(/[\s([（【]+$/, '').trim() || r.title;
  const series = r.category === 'tv' && /\bS\d{1,3}(?:E\d+)?\b|第.{1,3}[季集]/i.test(text);
  const fallback = year || series ? title.toLowerCase() + ':' + (year || 'series') : '#' + r.id;
  const identity = r.tmdbId ? 'tmdb:' + r.tmdbId : r.imdbId || (r.doubanId ? 'db:' + r.doubanId : fallback);
  return { title, year, key: r.category + ':' + identity };
}

export interface Group { key: string; title: string; year?: string; rows: Row[]; media?: Media }
export function groupRows(rows: Row[], details: Record<string, Media>) {
  const groups = new Map<string, Group>();
  const other: Row[] = [];
  // Join title/year-only rows to a known work only if that candidate is unique.
  const candidates = new Map<string,Set<string>>();
  const works = rows.map(r=>{
    const work = identify(r);
    const media = details[work.key];
    const key = media?.tmdbId ? r.category + ':tmdb:' + media.tmdbId : work.key;
    const alias = [r.category, work.title.toLowerCase(), work.year].join(':');
    const known = Boolean(r.tmdbId || r.imdbId || r.doubanId || media?.tmdbId);
    if (known && work.year) {
      if (!candidates.has(alias)) candidates.set(alias,new Set());
      candidates.get(alias)!.add(key);
    }
    return {r, work, key, alias, known, media};
  });
  for (const {r,work,key:identity,alias,known,media} of works) {
    if (!['tv','movie'].includes(r.category)) {
      other.push(r);
      continue;
    }
    const matches = candidates.get(alias);
    const key = !known && matches?.size === 1 ? Array.from(matches)[0]! : identity;
    if (!groups.has(key)) groups.set(key, { ...work, key, media, rows: [] });
    if (media?.title) groups.get(key)!.media = media;
    groups.get(key)!.rows.push(r);
  }
  const result = Array.from(groups.values());
  if (other.length) result.push({ key: 'flat', title: '', rows: other });
  return result;
}
