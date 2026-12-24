import type {
  ActivationRecord,
  ApiErrorPayload,
  ApiMetricsResponse,
  AppRelease,
  AuditLogRecord,
  AuthSessionResponse,
  Batch,
  DeviceRecord,
  GenerateLicensesResponse,
  LicenseType,
  MaskedLicense,
  OverviewResponse,
  PaginatedResponse,
  ReleaseChannel,
  TermsVersion,
  TotpSetupResponse,
} from '@/types/api';

const MUTATING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details?: unknown;

  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export function mapErrorMessage(status: number, code: string, serverMessage?: string): string {
  switch (code) {
    case 'INVALID_CREDENTIALS':
      return '用户名或密码错误，请核对后重试。';
    case 'ACCOUNT_DISABLED':
      return '该管理员账号已被禁用，请联系超级管理员。';
    case 'TOTP_REQUIRED':
      return '当前账号已启用双因素认证，请输入 6 位动态口令（TOTP）。';
    case 'INVALID_TOTP':
      return '6 位动态口令（TOTP）无效或已过期，请检查设备时间后重试。';
    case 'TOTP_SETUP_REQUIRED':
      return '安全策略要求必须先完成双因素认证（TOTP）绑定后才能继续操作。';
    case 'TOTP_NOT_SETUP':
      return '尚未初始化 TOTP 密钥，请先生成绑定二维码。';
    case 'CSRF_INVALID':
      return 'CSRF 安全令牌无效或已过期，请刷新页面后重试。';
    case 'UNAUTHORIZED':
      return '登录会话已过期或未登录，请重新登录。';
    case 'RATE_LIMITED':
      return '请求过于频繁，已触发安全限流，请稍后再试。';
    case 'VALIDATION_ERROR':
      return serverMessage || '请求参数校验失败，请检查输入内容。';
    default:
      break;
  }

  if (status === 401) {
    return serverMessage || '登录会话已失效，请重新登录。';
  }
  if (status === 403) {
    return serverMessage || '没有权限执行该操作，或安全校验未通过。';
  }
  if (status === 429) {
    return '操作过于频繁，已触发速率限制，请稍后再试。';
  }
  if (status >= 500) {
    return serverMessage || `服务端内部错误（HTTP ${status}），请稍后重试。`;
  }
  return serverMessage || `请求失败（HTTP ${status}）`;
}

export interface ApiClientConfig {
  baseUrl?: string;
  fetchFn?: typeof fetch;
  getCsrfToken?: () => string | null;
  setCsrfToken?: (token: string | null) => void;
  onUnauthorized?: (error: ApiError) => void;
  onTotpSetupRequired?: (error: ApiError) => void;
}

export class ApiClient {
  private baseUrl: string;
  private fetchFn: typeof fetch;
  private csrfToken: string | null = null;
  private getCsrfTokenCb?: () => string | null;
  private setCsrfTokenCb?: (token: string | null) => void;
  private onUnauthorizedCb?: (error: ApiError) => void;
  private onTotpSetupRequiredCb?: (error: ApiError) => void;

  constructor(config: ApiClientConfig = {}) {
    const envBase =
      typeof import.meta !== 'undefined' && import.meta.env
        ? (import.meta.env.VITE_API_BASE_URL as string | undefined)
        : undefined;
    this.baseUrl = (config.baseUrl ?? envBase ?? '').replace(/\/+$/, '');
    this.fetchFn = config.fetchFn ?? ((input, init) => globalThis.fetch(input, init));
    this.getCsrfTokenCb = config.getCsrfToken;
    this.setCsrfTokenCb = config.setCsrfToken;
    this.onUnauthorizedCb = config.onUnauthorized;
    this.onTotpSetupRequiredCb = config.onTotpSetupRequired;
  }

  configureHandlers(handlers: {
    getCsrfToken?: () => string | null;
    setCsrfToken?: (token: string | null) => void;
    onUnauthorized?: (error: ApiError) => void;
    onTotpSetupRequired?: (error: ApiError) => void;
  }): void {
    if (handlers.getCsrfToken) this.getCsrfTokenCb = handlers.getCsrfToken;
    if (handlers.setCsrfToken) this.setCsrfTokenCb = handlers.setCsrfToken;
    if (handlers.onUnauthorized) this.onUnauthorizedCb = handlers.onUnauthorized;
    if (handlers.onTotpSetupRequired) this.onTotpSetupRequiredCb = handlers.onTotpSetupRequired;
  }

  setCsrfToken(token: string | null): void {
    this.csrfToken = token;
    this.setCsrfTokenCb?.(token);
  }

  getCsrfToken(): string | null {
    return this.getCsrfTokenCb ? this.getCsrfTokenCb() : this.csrfToken;
  }

  private buildUrl(path: string, query?: Record<string, string | number | undefined | null>): string {
    const normalizedPath = path.startsWith('/') ? path : `/${path}`;
    const urlStr = `${this.baseUrl}${normalizedPath}`;
    if (!query) return urlStr;
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) {
      if (v !== undefined && v !== null && String(v) !== '') {
        params.set(k, String(v));
      }
    }
    const qs = params.toString();
    return qs ? `${urlStr}?${qs}` : urlStr;
  }

  async request<T>(
    method: string,
    path: string,
    options: {
      body?: unknown;
      query?: Record<string, string | number | undefined | null>;
      skipUnauthorizedHook?: boolean;
    } = {},
  ): Promise<T> {
    const upperMethod = method.toUpperCase();
    const headers = new Headers();
    headers.set('Accept', 'application/json');

    if (options.body !== undefined) {
      headers.set('Content-Type', 'application/json');
    }

    if (MUTATING_METHODS.has(upperMethod)) {
      const csrf = this.getCsrfToken();
      if (csrf) {
        headers.set('X-CSRF-Token', csrf);
      }
    }

    let response: Response;
    try {
      response = await this.fetchFn(this.buildUrl(path, options.query), {
        method: upperMethod,
        credentials: 'include',
        headers,
        body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      });
    } catch (err) {
      throw new ApiError(0, 'NETWORK_ERROR', '网络请求失败，请检查服务端是否运行或网络连接是否正常。', err);
    }

    const contentType = response.headers.get('content-type') || '';
    const isJson = contentType.includes('application/json');
    let parsed: unknown = null;
    if (isJson) {
      try {
        parsed = await response.json();
      } catch {
        parsed = null;
      }
    } else {
      const text = await response.text();
      parsed = text || null;
    }

    if (!response.ok) {
      const errPayload = (parsed && typeof parsed === 'object' ? parsed : {}) as ApiErrorPayload;
      const code = errPayload.code || (response.status === 401 ? 'UNAUTHORIZED' : response.status === 429 ? 'RATE_LIMITED' : 'HTTP_ERROR');
      const retryAfter = response.headers.get('Retry-After');
      let message = mapErrorMessage(response.status, code, errPayload.message);
      if (response.status === 429 && retryAfter) {
        message = `${message}（建议 ${retryAfter} 秒后重试）`;
      }
      const apiErr = new ApiError(response.status, code, message, errPayload.details);

      if (response.status === 401 && !options.skipUnauthorizedHook) {
        this.onUnauthorizedCb?.(apiErr);
      } else if (response.status === 403 && code === 'TOTP_SETUP_REQUIRED') {
        this.onTotpSetupRequiredCb?.(apiErr);
      }
      throw apiErr;
    }

    return parsed as T;
  }

  async downloadText(
    path: string,
    query?: Record<string, string | number | undefined | null>,
  ): Promise<{ text: string; filename: string }> {
    let response: Response;
    try {
      response = await this.fetchFn(this.buildUrl(path, query), {
        method: 'GET',
        credentials: 'include',
      });
    } catch (err) {
      throw new ApiError(0, 'NETWORK_ERROR', '导出请求失败，请检查网络连接。', err);
    }

    if (!response.ok) {
      let code = 'HTTP_ERROR';
      let serverMsg: string | undefined;
      try {
        const json = (await response.json()) as ApiErrorPayload;
        code = json.code || code;
        serverMsg = json.message;
      } catch {
        // ignore non-json
      }
      const apiErr = new ApiError(response.status, code, mapErrorMessage(response.status, code, serverMsg));
      if (response.status === 401) {
        this.onUnauthorizedCb?.(apiErr);
      } else if (response.status === 403 && code === 'TOTP_SETUP_REQUIRED') {
        this.onTotpSetupRequiredCb?.(apiErr);
      }
      throw apiErr;
    }

    const text = await response.text();
    const disp = response.headers.get('content-disposition') || '';
    const match = /filename="?([^";]+)"?/i.exec(disp);
    return {
      text,
      filename: match?.[1] || 'licenses-export.csv',
    };
  }

  // ---- Auth ----
  async login(payload: { username: string; password: string; totp_code?: string }): Promise<AuthSessionResponse> {
    const res = await this.request<AuthSessionResponse>('POST', '/api/v1/admin/auth/login', {
      body: payload,
      skipUnauthorizedHook: true,
    });
    this.setCsrfToken(res.csrf_token);
    return res;
  }

  async logout(): Promise<{ ok: boolean }> {
    try {
      return await this.request<{ ok: boolean }>('POST', '/api/v1/admin/auth/logout', {
        skipUnauthorizedHook: true,
      });
    } finally {
      this.setCsrfToken(null);
    }
  }

  async me(): Promise<AuthSessionResponse> {
    const res = await this.request<AuthSessionResponse>('GET', '/api/v1/admin/auth/me', {
      skipUnauthorizedHook: true,
    });
    this.setCsrfToken(res.csrf_token);
    return res;
  }

  setupTotp(): Promise<TotpSetupResponse> {
    return this.request<TotpSetupResponse>('POST', '/api/v1/admin/auth/totp/setup');
  }

  enableTotp(totpCode: string): Promise<{ ok: boolean; totp_enabled: boolean }> {
    return this.request<{ ok: boolean; totp_enabled: boolean }>('POST', '/api/v1/admin/auth/totp/enable', {
      body: { totp_code: totpCode },
    });
  }

  // ---- Overview ----
  getOverview(): Promise<OverviewResponse> {
    return this.request<OverviewResponse>('GET', '/api/v1/admin/overview');
  }

  // ---- Batches & Licenses ----
  getBatches(params: { page?: number; page_size?: number } = {}): Promise<PaginatedResponse<Batch>> {
    return this.request<PaginatedResponse<Batch>>('GET', '/api/v1/admin/batches', { query: params });
  }

  createBatch(payload: {
    name: string;
    note?: string;
    license_type: LicenseType;
    duration_days?: number | null;
    quantity?: number;
  }): Promise<{ batch: Batch }> {
    return this.request<{ batch: Batch }>('POST', '/api/v1/admin/batches', { body: payload });
  }

  generateLicenses(
    payload:
      | { batch_id: string; quantity?: number }
      | {
          name: string;
          note?: string;
          license_type: LicenseType;
          duration_days?: number | null;
          quantity: number;
        },
  ): Promise<GenerateLicensesResponse> {
    return this.request<GenerateLicensesResponse>('POST', '/api/v1/admin/licenses/generate', { body: payload });
  }

  getLicenses(
    params: { status?: string; batch_id?: string; q?: string; page?: number; page_size?: number } = {},
  ): Promise<PaginatedResponse<MaskedLicense>> {
    return this.request<PaginatedResponse<MaskedLicense>>('GET', '/api/v1/admin/licenses', { query: params });
  }

  revokeLicense(id: string, reason?: string): Promise<{ license: MaskedLicense }> {
    return this.request<{ license: MaskedLicense }>('POST', `/api/v1/admin/licenses/${encodeURIComponent(id)}/revoke`, {
      body: reason ? { reason } : {},
    });
  }

  extendLicense(id: string, days: number, reason?: string): Promise<{ license: MaskedLicense }> {
    return this.request<{ license: MaskedLicense }>('POST', `/api/v1/admin/licenses/${encodeURIComponent(id)}/extend`, {
      body: reason ? { days, reason } : { days },
    });
  }

  disableLicense(id: string, reason?: string): Promise<{ license: MaskedLicense }> {
    return this.request<{ license: MaskedLicense }>('POST', `/api/v1/admin/licenses/${encodeURIComponent(id)}/disable`, {
      body: reason ? { reason } : {},
    });
  }

  enableLicense(id: string, reason?: string): Promise<{ license: MaskedLicense }> {
    return this.request<{ license: MaskedLicense }>('POST', `/api/v1/admin/licenses/${encodeURIComponent(id)}/enable`, {
      body: reason ? { reason } : {},
    });
  }

  rebindLicense(id: string, reason?: string): Promise<{ license: MaskedLicense }> {
    return this.request<{ license: MaskedLicense }>('POST', `/api/v1/admin/licenses/${encodeURIComponent(id)}/rebind`, {
      body: reason ? { reason } : {},
    });
  }

  exportLicensesCsv(params: { status?: string; batch_id?: string } = {}): Promise<{ text: string; filename: string }> {
    return this.downloadText('/api/v1/admin/licenses/export', params);
  }

  // ---- Activations & Devices ----
  getActivations(
    params: { license_id?: string; device_id?: string; action?: string; page?: number; page_size?: number } = {},
  ): Promise<PaginatedResponse<ActivationRecord>> {
    return this.request<PaginatedResponse<ActivationRecord>>('GET', '/api/v1/admin/activations', { query: params });
  }

  getDevices(params: { status?: string; page?: number; page_size?: number } = {}): Promise<PaginatedResponse<DeviceRecord>> {
    return this.request<PaginatedResponse<DeviceRecord>>('GET', '/api/v1/admin/devices', { query: params });
  }

  revokeDevice(id: string, reason?: string): Promise<{ device: DeviceRecord }> {
    return this.request<{ device: DeviceRecord }>('POST', `/api/v1/admin/devices/${encodeURIComponent(id)}/revoke`, {
      body: reason ? { reason } : {},
    });
  }

  // ---- Audit Logs & Metrics ----
  getAuditLogs(
    params: { action?: string; actor_type?: string; page?: number; page_size?: number } = {},
  ): Promise<PaginatedResponse<AuditLogRecord>> {
    return this.request<PaginatedResponse<AuditLogRecord>>('GET', '/api/v1/admin/audit-logs', { query: params });
  }

  getMetrics(params: { hours?: number } = {}): Promise<ApiMetricsResponse> {
    return this.request<ApiMetricsResponse>('GET', '/api/v1/admin/metrics', { query: params });
  }

  // ---- Releases ----
  getReleases(
    params: { channel?: ReleaseChannel | ''; page?: number; page_size?: number } = {},
  ): Promise<PaginatedResponse<AppRelease>> {
    return this.request<PaginatedResponse<AppRelease>>('GET', '/api/v1/admin/releases', { query: params });
  }

  createRelease(payload: {
    version: string;
    version_code: number;
    channel: ReleaseChannel;
    download_url: string;
    sha256: string;
    size_bytes: number;
    min_supported_version_code?: number;
    changelog_md: string;
    manifest_payload_json: string;
    manifest_signature_b64: string;
  }): Promise<{ release: AppRelease }> {
    return this.request<{ release: AppRelease }>('POST', '/api/v1/admin/releases', { body: payload });
  }

  publishRelease(id: string): Promise<{ release: AppRelease }> {
    return this.request<{ release: AppRelease }>('POST', `/api/v1/admin/releases/${encodeURIComponent(id)}/publish`, {
      body: {},
    });
  }

  // ---- Terms ----
  getTerms(params: { status?: string; page?: number; page_size?: number } = {}): Promise<PaginatedResponse<TermsVersion>> {
    return this.request<PaginatedResponse<TermsVersion>>('GET', '/api/v1/admin/terms', { query: params });
  }

  createTerms(payload: {
    version: string;
    version_code: number;
    title: string;
    content_text: string;
    effective_at: string;
  }): Promise<{ terms: TermsVersion }> {
    return this.request<{ terms: TermsVersion }>('POST', '/api/v1/admin/terms', { body: payload });
  }

  publishTerms(id: string): Promise<{ terms: TermsVersion }> {
    return this.request<{ terms: TermsVersion }>('POST', `/api/v1/admin/terms/${encodeURIComponent(id)}/publish`, {
      body: {},
    });
  }
}

export const apiClient = new ApiClient();
