import { defineStore } from 'pinia';
import { computed, ref } from 'vue';
import { apiClient, ApiError } from '@/api/client';
import type { AdminUser, TotpSetupResponse } from '@/types/api';

export const useAuthStore = defineStore('auth', () => {
  const admin = ref<AdminUser | null>(null);
  const csrfToken = ref<string | null>(null);
  const totpRequired = ref(false);
  const totpPolicyRequired = ref(true);
  const totpSetupRequired = ref(false);
  const initialized = ref(false);
  const loading = ref(false);
  const totpSetupData = ref<TotpSetupResponse | null>(null);

  const isAuthenticated = computed(() => admin.value !== null);
  const isTotpEnabled = computed(() => Boolean(admin.value?.totp_enabled));

  apiClient.configureHandlers({
    getCsrfToken: () => csrfToken.value,
    setCsrfToken: (token) => {
      csrfToken.value = token;
    },
    onUnauthorized: () => {
      clearSession();
    },
    onTotpSetupRequired: () => {
      totpSetupRequired.value = true;
    },
  });

  function clearSession(): void {
    admin.value = null;
    csrfToken.value = null;
    totpRequired.value = false;
    totpSetupRequired.value = false;
    totpSetupData.value = null;
  }

  async function fetchMe(): Promise<boolean> {
    try {
      const res = await apiClient.me();
      const policyRequired = res.require_totp ?? true;
      admin.value = res.admin;
      csrfToken.value = res.csrf_token;
      totpRequired.value = false;
      totpPolicyRequired.value = policyRequired;
      totpSetupRequired.value = policyRequired && !res.totp_enabled;
      initialized.value = true;
      return true;
    } catch {
      clearSession();
      initialized.value = true;
      return false;
    }
  }

  async function login(username: string, password: string, totpCode?: string): Promise<{
    ok: boolean;
    needsTotpCode?: boolean;
    needsTotpSetup?: boolean;
    error?: string;
  }> {
    loading.value = true;
    try {
      const res = await apiClient.login({
        username: username.trim(),
        password,
        totp_code: totpCode?.trim() || undefined,
      });
      const policyRequired = res.require_totp ?? true;
      admin.value = res.admin;
      csrfToken.value = res.csrf_token;
      totpRequired.value = false;
      totpPolicyRequired.value = policyRequired;
      totpSetupRequired.value = policyRequired && !res.totp_enabled;
      initialized.value = true;
      return {
        ok: true,
        needsTotpSetup: policyRequired && !res.totp_enabled,
      };
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === 'TOTP_REQUIRED') {
          totpRequired.value = true;
          return { ok: false, needsTotpCode: true, error: err.message };
        }
        return { ok: false, error: err.message };
      }
      return { ok: false, error: '登录失败，请稍后重试。' };
    } finally {
      loading.value = false;
    }
  }

  async function startTotpSetup(): Promise<TotpSetupResponse> {
    const res = await apiClient.setupTotp();
    totpSetupData.value = res;
    return res;
  }

  async function confirmTotpEnable(totpCode: string): Promise<void> {
    await apiClient.enableTotp(totpCode.trim());
    if (admin.value) {
      admin.value = { ...admin.value, totp_enabled: true };
    }
    totpSetupRequired.value = false;
    totpSetupData.value = null;
  }

  async function logout(): Promise<void> {
    try {
      await apiClient.logout();
    } catch {
      // ignore logout transport failures and clear local state anyway
    } finally {
      clearSession();
    }
  }

  return {
    admin,
    csrfToken,
    totpRequired,
    totpPolicyRequired,
    totpSetupRequired,
    initialized,
    loading,
    totpSetupData,
    isAuthenticated,
    isTotpEnabled,
    clearSession,
    fetchMe,
    login,
    startTotpSetup,
    confirmTotpEnable,
    logout,
  };
});
