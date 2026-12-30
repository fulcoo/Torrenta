import { appApiPath, DIRECT_SESSION_EXPIRED } from './api';

let proof = '';
export async function pt<T>(path: string, body?: object, method = body ? 'POST' : 'GET', signal?: AbortSignal): Promise<T> {
  const response = await fetch(appApiPath('pt/' + path), {
    method, signal, headers: { 'Content-Type': 'application/json', 'X-Torrenta': proof || 'pt' },
    body: body && JSON.stringify(body),
  });
  if (response.status === 401) {
    proof = '';
    window.dispatchEvent(new Event(DIRECT_SESSION_EXPIRED));
  }
  if (response.ok && method === 'GET') proof = response.headers.get('X-Torrenta') || '';
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'failed');
  return result;
}

export type SiteType = 'private' | 'semi-private' | 'public';
export interface Site {
  id: string; indexer: string; name: string; address: string; enabled: boolean;
  interval: number; timeout: number; categories: Record<string, string>;
  type?: SiteType; missingInJackett?: boolean;
}
export interface SyncResult {
  total: number; created: number; updated: number; skipped: number; missing: number;
  failed: Pick<Site, 'indexer' | 'name'>[]; sites: Site[];
}
export interface Row {
  id: string; siteId: string; siteName: string; siteType?: SiteType; downloadType?: 'torrent' | 'magnet';
  title: string; subtitle: string;
  originalCategoryId: string | null; originalCategory: string | null; indexerCategory: string | null;
  category: string; size: number | null; publishTime: number | null; fetchedAt: number;
  seeders: number | null; leechers: number | null; completed: number | null;
  downloadFactor: number | null; uploadFactor: number | null; promotionExpireTime: number | null;
  resolution: string | null; videoCodec: string | null; source: string | null;
  imdbId?: string; tmdbId?: string; doubanId?: string; detailUrl?: string; infoHash?: string;
}
export interface Media { title?: string; year?: string; overview?: string; poster?: string; tmdbId?: string }
