import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { apiClient, ApiError } from '@/api/client';
import { useAuthStore } from '@/stores/auth';

describe('useAuthStore', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.restoreAllMocks();
  });

  it('handles TOTP_REQUIRED on login and completes login once TOTP code is provided', async () => {
    const loginSpy = vi
      .spyOn(apiClient, 'login')
      .mockRejectedValueOnce(new ApiError(403, 'TOTP_REQUIRED', '请输入 6 位动态口令'))
      .mockResolvedValueOnce({
        admin: { id: 'a1', username: 'root', role: 'superadmin', totp_enabled: true },
        csrf_token: 'csrf-1',
        totp_enabled: true,
      });

    const auth = useAuthStore();
    const first = await auth.login('root', 'pass');
    expect(first.ok).toBe(false);
    expect(first.needsTotpCode).toBe(true);
    expect(auth.totpRequired).toBe(true);

    const second = await auth.login('root', 'pass', '123456');
    expect(second.ok).toBe(true);
    expect(second.needsTotpSetup).toBe(false);
    expect(auth.isAuthenticated).toBe(true);
    expect(auth.csrfToken).toBe('csrf-1');
    expect(loginSpy).toHaveBeenCalledTimes(2);
  });

  it('supports guided TOTP setup and enable flow when totp_enabled is false', async () => {
    vi.spyOn(apiClient, 'login').mockResolvedValue({
      admin: { id: 'a1', username: 'root', role: 'superadmin', totp_enabled: false },
      csrf_token: 'csrf-2',
      totp_enabled: false,
    });
    vi.spyOn(apiClient, 'setupTotp').mockResolvedValue({
      secret_b32: 'JBSWY3DPEHPK3PXP',
      otpauth_uri: 'otpauth://totp/TankPilot:root?secret=JBSWY3DPEHPK3PXP&issuer=TankPilot',
      issuer: 'TankPilot',
      account: 'root',
    });
    vi.spyOn(apiClient, 'enableTotp').mockResolvedValue({ ok: true, totp_enabled: true });

    const auth = useAuthStore();
    const loginRes = await auth.login('root', 'pass');
    expect(loginRes.ok).toBe(true);
    expect(loginRes.needsTotpSetup).toBe(true);
    expect(auth.totpSetupRequired).toBe(true);

    const setup = await auth.startTotpSetup();
    expect(setup.secret_b32).toBe('JBSWY3DPEHPK3PXP');

    await auth.confirmTotpEnable('654321');
    expect(auth.isTotpEnabled).toBe(true);
    expect(auth.totpSetupRequired).toBe(false);
  });

  it('clears state on logout', async () => {
    vi.spyOn(apiClient, 'login').mockResolvedValue({
      admin: { id: 'a1', username: 'root', role: 'superadmin', totp_enabled: true },
      csrf_token: 'csrf-3',
      totp_enabled: true,
    });
    vi.spyOn(apiClient, 'logout').mockResolvedValue({ ok: true });

    const auth = useAuthStore();
    await auth.login('root', 'pass', '111222');
    expect(auth.isAuthenticated).toBe(true);

    await auth.logout();
    expect(auth.isAuthenticated).toBe(false);
    expect(auth.csrfToken).toBeNull();
  });
});
