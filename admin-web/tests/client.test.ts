import { describe, expect, it, vi } from 'vitest';
import { ApiClient, ApiError } from '@/api/client';

function jsonResponse(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      'Content-Type': 'application/json',
      ...headers,
    },
  });
}

describe('ApiClient', () => {
  it('uses baseUrl, sends credentials=include, and omits X-CSRF-Token on GET', async () => {
    const fetchMock = vi.fn(async () => jsonResponse(200, { ok: true }));
    const client = new ApiClient({
      baseUrl: 'http://127.0.0.1:8787/',
      fetchFn: fetchMock as unknown as typeof fetch,
    });
    client.setCsrfToken('csrf-secret-123');

    await client.request('GET', '/api/v1/admin/overview', { query: { hours: 24, empty: '' } });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('http://127.0.0.1:8787/api/v1/admin/overview?hours=24');
    expect(init.credentials).toBe('include');
    const headers = init.headers as Headers;
    expect(headers.get('X-CSRF-Token')).toBeNull();
  });

  it('attaches X-CSRF-Token on all mutating HTTP methods (POST/PUT/PATCH/DELETE)', async () => {
    const fetchMock = vi.fn(async () => jsonResponse(200, { ok: true }));
    const client = new ApiClient({
      fetchFn: fetchMock as unknown as typeof fetch,
      getCsrfToken: () => 'csrf-token-xyz',
    });

    for (const method of ['POST', 'PUT', 'PATCH', 'DELETE']) {
      await client.request(method, '/api/v1/admin/test', { body: { a: 1 } });
    }

    expect(fetchMock).toHaveBeenCalledTimes(4);
    for (const call of fetchMock.mock.calls) {
      const [, init] = call as unknown as [string, RequestInit];
      expect(init.credentials).toBe('include');
      expect((init.headers as Headers).get('X-CSRF-Token')).toBe('csrf-token-xyz');
    }
  });

  it('triggers onUnauthorized and throws Chinese ApiError on 401', async () => {
    const onUnauthorized = vi.fn();
    const fetchMock = vi.fn(async () =>
      jsonResponse(401, { code: 'UNAUTHORIZED', message: 'Unauthorized' }),
    );
    const client = new ApiClient({
      fetchFn: fetchMock as unknown as typeof fetch,
      onUnauthorized,
    });

    await expect(client.getOverview()).rejects.toMatchObject({
      name: 'ApiError',
      status: 401,
      code: 'UNAUTHORIZED',
    });
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
    try {
      await client.getOverview();
    } catch (e) {
      expect((e as ApiError).message).toContain('重新登录');
    }
  });

  it('handles 403 TOTP_REQUIRED and 403 TOTP_SETUP_REQUIRED cleanly in Chinese', async () => {
    const onTotpSetupRequired = vi.fn();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(403, { code: 'TOTP_REQUIRED' }))
      .mockResolvedValueOnce(jsonResponse(403, { code: 'TOTP_SETUP_REQUIRED' }));

    const client = new ApiClient({
      fetchFn: fetchMock as unknown as typeof fetch,
      onTotpSetupRequired,
    });

    await expect(client.login({ username: 'admin', password: 'pw' })).rejects.toMatchObject({
      status: 403,
      code: 'TOTP_REQUIRED',
      message: expect.stringContaining('动态口令'),
    });

    await expect(client.getOverview()).rejects.toMatchObject({
      status: 403,
      code: 'TOTP_SETUP_REQUIRED',
      message: expect.stringContaining('绑定'),
    });
    expect(onTotpSetupRequired).toHaveBeenCalledTimes(1);
  });

  it('handles 429 rate limiting with Chinese message and Retry-After', async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(429, { code: 'RATE_LIMITED' }, { 'Retry-After': '45' }),
    );
    const client = new ApiClient({ fetchFn: fetchMock as unknown as typeof fetch });

    await expect(client.login({ username: 'admin', password: 'pw' })).rejects.toMatchObject({
      status: 429,
      code: 'RATE_LIMITED',
      message: expect.stringContaining('45 秒'),
    });
  });
});
