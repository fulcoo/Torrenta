import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { appApiPath, resolveBaseUrl, api } from '../api';
import { safeStorage } from '@/utils/storage';
import { QBittorrentAdapter } from '../adapters/qbittorrent';
import axios from 'axios';

describe('api service', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('keeps successful and failed connection probes away from the active endpoint', async () => {
    const original = { url: 'https://active.invalid', username: 'original' };
    safeStorage.setJSON('torrenta_app_config', original);
    const probe = axios.create();
    const create = vi.spyOn(axios, 'create').mockReturnValue(probe);
    vi.spyOn(probe, 'post').mockResolvedValue({ data: 'Ok.' });
    vi.spyOn(probe, 'get').mockRejectedValueOnce(Error('offline')).mockResolvedValue({ data: {} });
    const driver = new QBittorrentAdapter();
    await expect(driver.connect('https://other.invalid', 'test', '', true)).rejects.toThrow('offline');
    expect(safeStorage.getJSON('torrenta_app_config', {})).toEqual(original);
    expect(await driver.connect('https://other.invalid', 'test', '', true)).toBe(true);
    expect(create).toHaveBeenCalledWith(expect.objectContaining({ baseURL: 'https://other.invalid/api/v2' }));
    expect(safeStorage.getJSON('torrenta_app_config', {})).toEqual(original);
  });

  describe('resolveBaseUrl', () => {
    it('should return default /api/v2 if undefined or empty', () => {
      expect(resolveBaseUrl()).toBe('/api/v2');
      expect(resolveBaseUrl('')).toBe('/api/v2');
      expect(resolveBaseUrl('   ')).toBe('/api/v2');
    });

    it('should prepend http:// if not starting with protocol or slash', () => {
      expect(resolveBaseUrl('127.0.0.1:8080')).toBe('http://127.0.0.1:8080/api/v2');
      expect(resolveBaseUrl('localhost')).toBe('http://localhost/api/v2');
    });

    it('should return relative path if starting with a slash', () => {
      expect(resolveBaseUrl('/my-custom-proxy')).toBe('/my-custom-proxy');
    });

    it('uses the gateway base for app APIs and a saved default qBittorrent path', () => {
      vi.stubEnv('BASE_URL', '/app/torrenta/');

      expect(appApiPath('user-settings')).toBe('/app/torrenta/api/user-settings');
      expect(appApiPath('torrenta-autologin')).toBe('/app/torrenta/api/torrenta-autologin');
      expect(resolveBaseUrl()).toBe('/app/torrenta/api/v2');
      expect(resolveBaseUrl('/api/v2')).toBe('/app/torrenta/api/v2');
      expect(resolveBaseUrl('https://qb.example.com')).toBe('https://qb.example.com/api/v2');
    });

    it('should handle full HTTP/HTTPS urls and append /api/v2 if missing', () => {
      expect(resolveBaseUrl('http://192.168.1.50:8080')).toBe('http://192.168.1.50:8080/api/v2');
      expect(resolveBaseUrl('https://qb.myhost.com/')).toBe('https://qb.myhost.com/api/v2');
    });

    it('should not duplicate /api/v2 if already present', () => {
      expect(resolveBaseUrl('http://localhost:8080/api/v2')).toBe('http://localhost:8080/api/v2');
      expect(resolveBaseUrl('https://myhost.com/api/v2/')).toBe('https://myhost.com/api/v2');
    });
  });

  describe('axios request interceptor', () => {
    it('should rewrite baseURL when custom app config exists', async () => {
      // Mock safeStorage config
      safeStorage.setJSON('torrenta_app_config', { url: 'https://seedbox.com:9000' });

      // Trigger the request interceptor manually or mock the config passed to it
      // Let's find the request interceptor handler
      // api.interceptors.request has a handlers list
      // In Axios, each handler is an object with { fulfilled: Function, rejected: Function }
      const requestHandlers = (api.interceptors.request as any).handlers;
      expect(requestHandlers.length).toBeGreaterThan(0);
      
      const interceptor = requestHandlers[0].fulfilled;
      const dummyConfig = { baseURL: '' } as any;
      const updatedConfig = interceptor(dummyConfig);

      expect(updatedConfig.baseURL).toBe('https://seedbox.com:9000/api/v2');
    });

    it('should map localhost:8080 or 127.0.0.1:8080 to /api/v2 in DEV mode to bypass CORS', () => {
      safeStorage.setJSON('torrenta_app_config', { url: 'http://localhost:8080' });

      const requestHandlers = (api.interceptors.request as any).handlers;
      const interceptor = requestHandlers[0].fulfilled;
      const dummyConfig = { baseURL: '' } as any;
      const updatedConfig = interceptor(dummyConfig);

      expect(updatedConfig.baseURL).toBe('/api/v2');
    });

    it('should fallback to default baseURL when no custom config exists', () => {
      const requestHandlers = (api.interceptors.request as any).handlers;
      const interceptor = requestHandlers[0].fulfilled;
      const dummyConfig = { baseURL: '' } as any;
      const updatedConfig = interceptor(dummyConfig);

      expect(updatedConfig.baseURL).toBe('/api/v2');
    });
  });

  describe('silent re-authentication', () => {
    it('should return false if no credentials stored', async () => {
      const { silentReauth } = await import('../api');
      const result = await silentReauth();
      expect(result).toBe(false);
    });
  });
});

