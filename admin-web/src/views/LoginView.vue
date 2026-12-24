<script setup lang="ts">
import { onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import QRCode from 'qrcode';
import { useAuthStore } from '@/stores/auth';
import { useThemeStore } from '@/stores/theme';
import { useToastStore } from '@/stores/toast';
import { ApiError } from '@/api/client';

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const theme = useThemeStore();
const toast = useToastStore();

const username = ref('');
const password = ref('');
const totpCode = ref('');
const errorMsg = ref('');
const needsTotpInput = ref(false);

// TOTP guided setup state
const setupStepActive = ref(false);
const setupLoading = ref(false);
const qrDataUrl = ref('');
const verifySetupCode = ref('');
const setupError = ref('');

async function renderQr(uri: string): Promise<void> {
  try {
    qrDataUrl.value = await QRCode.toDataURL(uri, {
      width: 184,
      margin: 1,
      color: {
        dark: '#0f172a',
        light: '#ffffff',
      },
    });
  } catch {
    qrDataUrl.value = '';
  }
}

async function initTotpSetup(): Promise<void> {
  setupStepActive.value = true;
  setupLoading.value = true;
  setupError.value = '';
  try {
    const data = await auth.startTotpSetup();
    await renderQr(data.otpauth_uri);
  } catch (err) {
    setupError.value = err instanceof ApiError ? err.message : '初始化 TOTP 失败，请重试。';
  } finally {
    setupLoading.value = false;
  }
}

onMounted(async () => {
  if (auth.isAuthenticated && (!auth.isTotpEnabled || route.query.step === 'totp-setup')) {
    await initTotpSetup();
  }
});

watch(
  () => route.query.step,
  async (step) => {
    if (step === 'totp-setup' && auth.isAuthenticated && !auth.isTotpEnabled) {
      await initTotpSetup();
    }
  },
);

async function handleLogin(): Promise<void> {
  errorMsg.value = '';
  if (!username.value.trim() || !password.value) {
    errorMsg.value = '请输入用户名和密码。';
    return;
  }
  const result = await auth.login(username.value, password.value, totpCode.value);
  if (!result.ok) {
    if (result.needsTotpCode) {
      needsTotpInput.value = true;
    }
    errorMsg.value = result.error || '登录失败。';
    return;
  }
  if (result.needsTotpSetup) {
    toast.info('登录成功，请完成 TOTP 双因素认证绑定。');
    await initTotpSetup();
    return;
  }
  toast.success('登录成功');
  await router.replace('/');
}

async function handleEnableTotp(): Promise<void> {
  setupError.value = '';
  const code = verifySetupCode.value.trim();
  if (!/^\d{6}$/.test(code)) {
    setupError.value = '请输入有效的 6 位数字动态口令。';
    return;
  }
  setupLoading.value = true;
  try {
    await auth.confirmTotpEnable(code);
    toast.success('TOTP 双因素认证已启用');
    await router.replace('/');
  } catch (err) {
    setupError.value = err instanceof ApiError ? err.message : '启用 TOTP 失败，请重试。';
  } finally {
    setupLoading.value = false;
  }
}

async function skipSetupForNow(): Promise<void> {
  await router.replace('/');
}
</script>

<template>
  <div class="login-page">
    <div class="login-card card">
      <div class="login-header">
        <div>
          <h1 class="page-title">TankPilot 管理控制台</h1>
          <p class="page-subtitle">授权核销、设备绑定、条款与更新发布中心</p>
        </div>
        <button type="button" class="btn btn-sm" @click="theme.toggle()">
          {{ theme.mode === 'dark' ? '浅色' : '深色' }}
        </button>
      </div>

      <template v-if="!setupStepActive">
        <form @submit.prevent="handleLogin" class="login-form" data-testid="login-form">
          <div v-if="errorMsg" class="alert alert-danger" data-testid="login-error">
            {{ errorMsg }}
          </div>

          <div class="form-field">
            <label class="form-label" for="login-username">管理员用户名</label>
            <input
              id="login-username"
              v-model="username"
              type="text"
              class="input"
              autocomplete="username"
              placeholder="请输入管理员账号"
              data-testid="login-username"
            />
          </div>

          <div class="form-field">
            <label class="form-label" for="login-password">登录密码</label>
            <input
              id="login-password"
              v-model="password"
              type="password"
              class="input"
              autocomplete="current-password"
              placeholder="请输入密码"
              data-testid="login-password"
            />
          </div>

          <div class="form-field">
            <label class="form-label" for="login-totp">
              6 位 TOTP 动态口令
              <span v-if="needsTotpInput" style="color: var(--warning)">（必填）</span>
              <span v-else style="color: var(--text-muted)">（已启用时填写）</span>
            </label>
            <input
              id="login-totp"
              v-model="totpCode"
              type="text"
              inputmode="numeric"
              maxlength="6"
              class="input mono tabular-nums"
              placeholder="000000"
              data-testid="login-totp"
            />
          </div>

          <button type="submit" class="btn btn-primary" :disabled="auth.loading" data-testid="login-submit">
            {{ auth.loading ? '正在验证...' : '安全登录' }}
          </button>
        </form>
      </template>

      <template v-else>
        <div class="totp-setup" data-testid="totp-setup-panel">
          <div class="alert alert-info">
            请使用支持 TOTP（RFC 6238）的验证器扫描下方二维码或手动输入密钥，然后输入 6 位验证码完成绑定。
          </div>

          <div v-if="setupError" class="alert alert-danger">{{ setupError }}</div>

          <div v-if="auth.totpSetupData" class="totp-secret-box">
            <div v-if="qrDataUrl" class="qr-wrap">
              <img :src="qrDataUrl" alt="TOTP 绑定二维码" width="184" height="184" />
            </div>
            <div class="form-field">
              <label class="form-label">手动绑定密钥 (Base32)</label>
              <input
                type="text"
                class="input mono"
                readonly
                :value="auth.totpSetupData.secret_b32"
                data-testid="totp-secret-b32"
              />
            </div>
            <div class="form-field">
              <label class="form-label">OtpAuth URI</label>
              <input
                type="text"
                class="input mono"
                readonly
                :value="auth.totpSetupData.otpauth_uri"
                data-testid="totp-otpauth-uri"
              />
            </div>
          </div>

          <form @submit.prevent="handleEnableTotp" class="login-form" data-testid="totp-enable-form">
            <div class="form-field">
              <label class="form-label" for="setup-totp-code">验证 6 位动态口令</label>
              <input
                id="setup-totp-code"
                v-model="verifySetupCode"
                type="text"
                inputmode="numeric"
                maxlength="6"
                class="input mono tabular-nums"
                placeholder="输入验证器显示的 6 位数字"
                data-testid="totp-enable-input"
              />
            </div>
            <div class="toolbar" style="justify-content: space-between">
              <button type="button" class="btn btn-ghost" @click="skipSetupForNow">
                暂不绑定（进入后台）
              </button>
              <button
                type="submit"
                class="btn btn-primary"
                :disabled="setupLoading"
                data-testid="totp-enable-submit"
              >
                {{ setupLoading ? '正在启用...' : '验证并启用 TOTP' }}
              </button>
            </div>
          </form>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.login-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
}

.login-card {
  width: 100%;
  max-width: 440px;
  padding: 26px;
}

.login-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 20px;
}

.login-form,
.totp-setup {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.totp-secret-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border-radius: var(--radius-md);
  background: var(--bg-elevated);
  border: 1px solid var(--border-subtle);
}

.qr-wrap {
  display: flex;
  justify-content: center;
  padding: 10px;
  background: #ffffff;
  border-radius: var(--radius-sm);
  align-self: center;
}
</style>
