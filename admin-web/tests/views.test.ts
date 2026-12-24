import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { createMemoryHistory, createRouter } from 'vue-router';
import { apiClient, ApiError } from '@/api/client';
import LoginView from '@/views/LoginView.vue';
import OverviewView from '@/views/OverviewView.vue';
import BatchesLicensesView from '@/views/BatchesLicensesView.vue';
import ActivationsDevicesView from '@/views/ActivationsDevicesView.vue';
import AuditMetricsView from '@/views/AuditMetricsView.vue';
import ReleasesView from '@/views/ReleasesView.vue';
import TermsView from '@/views/TermsView.vue';

function makeTestRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/login', component: LoginView },
      { path: '/', component: { template: '<div>overview</div>' } },
      { path: '/batches', component: { template: '<div>batches</div>' } },
      { path: '/activations', component: { template: '<div>activations</div>' } },
      { path: '/audit', component: { template: '<div>audit</div>' } },
      { path: '/releases', component: { template: '<div>releases</div>' } },
      { path: '/terms', component: { template: '<div>terms</div>' } },
    ],
  });
}

describe('Admin Views & Confirmation Guards', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
  });

  it('LoginView displays TOTP prompt on TOTP_REQUIRED and guided TOTP setup when totp_enabled=false', async () => {
    vi.spyOn(apiClient, 'login')
      .mockRejectedValueOnce(new ApiError(403, 'TOTP_REQUIRED', '请输入 6 位动态口令（TOTP）。'))
      .mockResolvedValueOnce({
        admin: { id: 'a1', username: 'admin', role: 'superadmin', totp_enabled: false },
        csrf_token: 'csrf-a',
        totp_enabled: false,
      });
    vi.spyOn(apiClient, 'setupTotp').mockResolvedValue({
      secret_b32: 'ABCDEF234567',
      otpauth_uri: 'otpauth://totp/TankPilot:admin?secret=ABCDEF234567&issuer=TankPilot',
      issuer: 'TankPilot',
      account: 'admin',
    });
    const enableSpy = vi.spyOn(apiClient, 'enableTotp').mockResolvedValue({ ok: true, totp_enabled: true });

    const router = makeTestRouter();
    await router.push('/login');
    await router.isReady();

    const wrapper = mount(LoginView, {
      global: { plugins: [router] },
    });

    await wrapper.get('[data-testid="login-username"]').setValue('admin');
    await wrapper.get('[data-testid="login-password"]').setValue('secret123');
    await wrapper.get('[data-testid="login-form"]').trigger('submit.prevent');
    await flushPromises();

    expect(wrapper.get('[data-testid="login-error"]').text()).toContain('动态口令');

    await wrapper.get('[data-testid="login-form"]').trigger('submit.prevent');
    await flushPromises();

    expect(wrapper.find('[data-testid="totp-setup-panel"]').exists()).toBe(true);
    expect((wrapper.get('[data-testid="totp-secret-b32"]').element as HTMLInputElement).value).toBe('ABCDEF234567');

    await wrapper.get('[data-testid="totp-enable-input"]').setValue('123456');
    await wrapper.get('[data-testid="totp-enable-form"]').trigger('submit.prevent');
    await flushPromises();

    expect(enableSpy).toHaveBeenCalledWith('123456');
  });

  it('BatchesLicensesView shows 暂无数据 when empty, shows one-time codes modal once, and requires double confirmation for revoke', async () => {
    vi.spyOn(apiClient, 'getBatches').mockResolvedValue({ items: [], total: 0, page: 1, page_size: 50 });
    const getLicensesSpy = vi
      .spyOn(apiClient, 'getLicenses')
      .mockResolvedValueOnce({ items: [], total: 0, page: 1, page_size: 20 })
      .mockResolvedValue({
        items: [
          {
            id: 'lic-1',
            batch_id: 'b-1',
            code_prefix: 'TP-A1',
            code_masked: 'TP-A1***-*****-****',
            license_type: 'month',
            duration_days: 30,
            status: 'active',
            bound_device_id: 'dev-12345678',
            activated_at: '2026-12-24T10:00:00Z',
            expires_at: '2027-01-23T10:00:00Z',
            license_version: 1,
            rebind_count: 0,
            created_at: '2026-12-24T10:00:00Z',
            updated_at: '2026-12-24T10:00:00Z',
          },
        ],
        total: 1,
        page: 1,
        page_size: 20,
      });

    vi.spyOn(apiClient, 'generateLicenses').mockResolvedValue({
      batch: {
        id: 'b-1',
        name: '首批月卡',
        note: '测试',
        license_type: 'month',
        duration_days: 30,
        quantity: 1,
        created_by: 'a1',
        created_at: '2026-12-24T10:00:00Z',
      },
      codes: ['TP-A1BCD-EFGHJ-KLMNP-QRSTU-VWXYZ-123'],
      licenses: [],
    });
    const revokeSpy = vi.spyOn(apiClient, 'revokeLicense').mockResolvedValue({
      license: {
        id: 'lic-1',
        batch_id: 'b-1',
        code_prefix: 'TP-A1',
        code_masked: 'TP-A1***-*****-****',
        license_type: 'month',
        duration_days: 30,
        status: 'revoked',
        bound_device_id: 'dev-12345678',
        activated_at: '2026-12-24T10:00:00Z',
        expires_at: '2027-01-23T10:00:00Z',
        license_version: 2,
        rebind_count: 0,
        created_at: '2026-12-24T10:00:00Z',
        updated_at: '2026-12-24T10:05:00Z',
      },
    });

    const wrapper = mount(BatchesLicensesView);
    await flushPromises();

    expect(wrapper.get('[data-testid="batches-empty"]').text()).toBe('暂无数据');
    expect(wrapper.get('[data-testid="licenses-empty"]').text()).toBe('暂无数据');

    await wrapper.get('[data-testid="batch-name-input"]').setValue('首批月卡');
    await wrapper.get('[data-testid="batch-quantity-input"]').setValue(1);
    await wrapper.get('[data-testid="create-batch-form"]').trigger('submit.prevent');
    await flushPromises();

    expect(wrapper.find('[data-testid="one-time-codes-modal"]').exists()).toBe(true);
    expect(wrapper.get('[data-testid="one-time-codes-modal"]').text()).toContain('仅展示一次');
    expect((wrapper.get('[data-testid="one-time-codes-textarea"]').element as HTMLTextAreaElement).value).toContain(
      'TP-A1BCD-EFGHJ-KLMNP-QRSTU-VWXYZ-123',
    );
    await wrapper.get('[data-testid="close-codes-modal-btn"]').trigger('click');
    await flushPromises();

    expect(getLicensesSpy).toHaveBeenCalledTimes(2);

    // Trigger revoke -> requires 2-step confirmation + checkbox
    await wrapper.get('[data-testid="revoke-btn-lic-1"]').trigger('click');
    expect(wrapper.find('[data-testid="confirm-modal"]').exists()).toBe(true);

    // Step 1 click advances to Step 2, does NOT call revoke yet
    await wrapper.get('[data-testid="confirm-submit-btn"]').trigger('click');
    expect(revokeSpy).not.toHaveBeenCalled();

    // Step 2 submit disabled until checkbox checked
    const submitBtn = wrapper.get('[data-testid="confirm-submit-btn"]');
    expect((submitBtn.element as HTMLButtonElement).disabled).toBe(true);

    await wrapper.get('[data-testid="double-confirm-checkbox"]').setValue(true);
    await submitBtn.trigger('click');
    await flushPromises();

    expect(revokeSpy).toHaveBeenCalledTimes(1);
    expect(revokeSpy).toHaveBeenCalledWith('lic-1', '');
  });

  it('TermsView and ReleasesView require double confirmation before publishing', async () => {
    vi.spyOn(apiClient, 'getTerms').mockResolvedValue({
      items: [
        {
          id: 'term-1',
          version: '1.0.0',
          version_code: 1,
          title: '用户条款',
          content_text: '正文内容',
          content_sha256: 'abc',
          effective_at: '2026-12-24T00:00:00Z',
          status: 'draft',
          signature_b64: '',
          published_at: null,
          created_at: '2026-12-24T00:00:00Z',
        },
      ],
      total: 1,
      page: 1,
      page_size: 50,
    });
    const publishTermsSpy = vi.spyOn(apiClient, 'publishTerms').mockResolvedValue({
      terms: {
        id: 'term-1',
        version: '1.0.0',
        version_code: 1,
        title: '用户条款',
        content_text: '正文内容',
        content_sha256: 'abc',
        effective_at: '2026-12-24T00:00:00Z',
        status: 'published',
        signature_b64: 'sig',
        published_at: '2026-12-24T10:00:00Z',
        created_at: '2026-12-24T00:00:00Z',
      },
    });

    const termsWrapper = mount(TermsView);
    await flushPromises();
    await termsWrapper.get('[data-testid="publish-terms-btn-term-1"]').trigger('click');
    await termsWrapper.get('[data-testid="confirm-submit-btn"]').trigger('click');
    expect(publishTermsSpy).not.toHaveBeenCalled();
    await termsWrapper.get('[data-testid="double-confirm-checkbox"]').setValue(true);
    await termsWrapper.get('[data-testid="confirm-submit-btn"]').trigger('click');
    await flushPromises();
    expect(publishTermsSpy).toHaveBeenCalledWith('term-1');

    vi.spyOn(apiClient, 'getReleases').mockResolvedValue({
      items: [
        {
          id: 'rel-1',
          version: '0.1.0-alpha.1',
          version_code: 100,
          channel: 'stable',
          download_url: 'https://example.com/app.zip',
          sha256: '0'.repeat(64),
          size_bytes: 1024,
          min_supported_version_code: 100,
          changelog_md: 'init',
          manifest_payload_json: '{}',
          manifest_signature_b64: 'sig',
          is_published: 0,
          published_at: null,
          created_at: '2026-12-24T00:00:00Z',
        },
      ],
      total: 1,
      page: 1,
      page_size: 50,
    });
    const publishReleaseSpy = vi.spyOn(apiClient, 'publishRelease').mockResolvedValue({
      release: {
        id: 'rel-1',
        version: '0.1.0-alpha.1',
        version_code: 100,
        channel: 'stable',
        download_url: 'https://example.com/app.zip',
        sha256: '0'.repeat(64),
        size_bytes: 1024,
        min_supported_version_code: 100,
        changelog_md: 'init',
        manifest_payload_json: '{}',
        manifest_signature_b64: 'sig',
        is_published: 1,
        published_at: '2026-12-24T10:00:00Z',
        created_at: '2026-12-24T00:00:00Z',
      },
    });

    const relWrapper = mount(ReleasesView);
    await flushPromises();
    await relWrapper.get('[data-testid="publish-release-btn-rel-1"]').trigger('click');
    await relWrapper.get('[data-testid="confirm-submit-btn"]').trigger('click');
    expect(publishReleaseSpy).not.toHaveBeenCalled();
    await relWrapper.get('[data-testid="double-confirm-checkbox"]').setValue(true);
    await relWrapper.get('[data-testid="confirm-submit-btn"]').trigger('click');
    await flushPromises();
    expect(publishReleaseSpy).toHaveBeenCalledWith('rel-1');
  });

  it('OverviewView, ActivationsDevicesView, and AuditMetricsView render real data and empty states cleanly', async () => {
    vi.spyOn(apiClient, 'getOverview').mockResolvedValue({
      licenses_by_status: { unused: 5, active: 3, revoked: 1, expired: 0, disabled: 1 },
      total_licenses: 10,
      total_batches: 2,
      active_devices: 3,
      revoked_devices: 1,
      recent_24h_requests: 42,
      recent_24h_errors: 2,
      published_terms_version: '1.0.0',
      latest_releases: { stable: null, beta: null },
    });

    const router = makeTestRouter();
    const overviewWrapper = mount(OverviewView, { global: { plugins: [router] } });
    await flushPromises();
    expect(overviewWrapper.text()).toContain('42');
    expect(overviewWrapper.text()).toContain('v1.0.0');
    expect(overviewWrapper.text()).toContain('暂无数据');

    vi.spyOn(apiClient, 'getActivations').mockResolvedValue({ items: [], total: 0, page: 1, page_size: 20 });
    vi.spyOn(apiClient, 'getDevices').mockResolvedValue({
      items: [
        {
          id: 'dev-1',
          device_fingerprint_hash: 'h1',
          device_public_key_b64: 'pk1',
          device_label: 'Win11-x64',
          status: 'active',
          first_seen_at: '2026-12-24T09:00:00Z',
          last_seen_at: '2026-12-24T10:00:00Z',
        },
      ],
      total: 1,
      page: 1,
      page_size: 20,
    });
    const revokeDeviceSpy = vi.spyOn(apiClient, 'revokeDevice').mockResolvedValue({
      device: {
        id: 'dev-1',
        device_fingerprint_hash: 'h1',
        device_public_key_b64: 'pk1',
        device_label: 'Win11-x64',
        status: 'revoked',
        first_seen_at: '2026-12-24T09:00:00Z',
        last_seen_at: '2026-12-24T10:00:00Z',
      },
    });

    const actWrapper = mount(ActivationsDevicesView);
    await flushPromises();
    expect(actWrapper.text()).toContain('暂无数据');
    expect(actWrapper.text()).toContain('Win11-x64');
    await actWrapper.get('[data-testid="revoke-device-btn-dev-1"]').trigger('click');
    await actWrapper.get('[data-testid="confirm-submit-btn"]').trigger('click');
    expect(revokeDeviceSpy).not.toHaveBeenCalled();
    await actWrapper.get('[data-testid="double-confirm-checkbox"]').setValue(true);
    await actWrapper.get('[data-testid="confirm-submit-btn"]').trigger('click');
    await flushPromises();
    expect(revokeDeviceSpy).toHaveBeenCalledWith('dev-1', '');

    vi.spyOn(apiClient, 'getAuditLogs').mockResolvedValue({ items: [], total: 0, page: 1, page_size: 20 });
    vi.spyOn(apiClient, 'getMetrics').mockResolvedValue({
      items: [],
      summary: { total_requests: 0, by_status: {}, by_route: {} },
    });
    const auditWrapper = mount(AuditMetricsView);
    await flushPromises();
    expect(auditWrapper.text()).toContain('暂无数据');
  });
});
