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
const copiedSecret = ref(false);

async function renderQr(uri: string): Promise<void> {
  try {
    qrDataUrl.value = await QRCode.toDataURL(uri, {
      width: 188,
      margin: 2,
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

async function copySecret(): Promise<void> {
  const secret = auth.totpSetupData?.secret_b32;
  if (!secret) return;
  try {
    await navigator.clipboard.writeText(secret);
    copiedSecret.value = true;
    setTimeout(() => {
      copiedSecret.value = false;
    }, 2200);
  } catch {
    copiedSecret.value = false;
  }
}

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
    <div class="login-topbar">
      <div class="login-brand-mini">
        <span class="mini-dot" />
        <span>TankPilot 控制台</span>
      </div>
      <button type="button" class="btn btn-sm" @click="theme.toggle()">
        {{ theme.mode === 'dark' ? '浅色外观' : '深色外观' }}
      </button>
    </div>

    <div class="login-card card">
      <div class="login-brand-head">
        <div class="login-emblem" aria-hidden="true">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none">
            <path
              d="M12 2.5L20 6.5V12.5C20 17.2 16.6 20.6 12 22C7.4 20.6 4 17.2 4 12.5V6.5L12 2.5Z"
              stroke="currentColor"
              stroke-width="2"
              stroke-linejoin="round"
            />
            <path
              d="M8.5 10H15.5M12 10V16.5"
              stroke="currentColor"
              stroke-width="2.1"
              stroke-linecap="round"
            />
          </svg>
        </div>
        <div>
          <h1 class="login-title">TankPilot 管理控制台</h1>
          <p class="login-subtitle">
            {{
              setupStepActive
                ? '绑定双因素认证（TOTP），保护管理操作安全'
                : '授权核销、设备绑定、协议与版本发布中心'
            }}
          </p>
        </div>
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
              <span v-if="needsTotpInput" style="color: var(--warning-fg)">（必填）</span>
              <span v-else style="color: var(--text-muted)">（首次绑定前可留空）</span>
            </label>
            <input
              id="login-totp"
              v-model="totpCode"
              type="text"
              inputmode="numeric"
              maxlength="6"
              class="input mono tabular-nums totp-input"
              placeholder="000000"
              data-testid="login-totp"
            />
          </div>

          <button
            type="submit"
            class="btn btn-primary login-submit-btn"
            :disabled="auth.loading"
            data-testid="login-submit"
          >
            {{ auth.loading ? '正在验证身份...' : '安全登录' }}
          </button>
        </form>
      </template>

      <template v-else>
        <div class="totp-setup" data-testid="totp-setup-panel">
          <div class="alert alert-info">
            请使用支持 TOTP（RFC 6238）的验证器扫描下方二维码或手动复制密钥，然后输入 6 位验证码完成绑定。
          </div>

          <div v-if="setupError" class="alert alert-danger">{{ setupError }}</div>

          <div v-if="auth.totpSetupData" class="totp-secret-box">
            <div v-if="qrDataUrl" class="qr-wrap">
              <img :src="qrDataUrl" alt="TOTP 绑定二维码" width="188" height="188" />
            </div>
            <div class="form-field">
              <label class="form-label">手动绑定密钥 (Base32)</label>
              <div class="secret-row">
                <input
                  type="text"
                  class="input mono"
                  readonly
                  :value="auth.totpSetupData.secret_b32"
                  data-testid="totp-secret-b32"
                />
                <button type="button" class="btn btn-sm" @click="copySecret">
                  {{ copiedSecret ? '已复制' : '复制' }}
                </button>
              </div>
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
                class="input mono tabular-nums totp-input"
                placeholder="输入验证器显示的 6 位数字"
                data-testid="totp-enable-input"
              />
            </div>
            <div class="toolbar" style="justify-content: space-between; margin-top: 4px">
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

      <div class="login-foot">
        <span>Ed25519 签名校验</span>
        <span>·</span>
        <span>HttpOnly 严格会话</span>
        <span>·</span>
        <span>全操作审计留痕</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.login-page {
  position: relative;
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 64px 20px 32px;
  background-color: var(--bg-canvas);
  background-image:
    radial-gradient(640px 340px at 50% 18%, rgba(59, 130, 246, 0.11), transparent 72%),
    radial-gradient(var(--grid-dot) 1px, transparent 1px);
  background-size: auto, 24px 24px;
}

.login-topbar {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  height: 56px;
  padding: 0 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.login-brand-mini {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-secondary);
}

.mini-dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  background: var(--accent);
}

.login-card {
  width: 100%;
  max-width: 448px;
  padding: 28px 28px 22px;
  border-radius: var(--radius-xl);
  border-color: var(--border-default);
}

.login-brand-head {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 22px;
}

.login-emblem {
  width: 44px;
  height: 44px;
  border-radius: 12px;
  background: linear-gradient(155deg, var(--accent) 0%, #1d4ed8 100%);
  color: #ffffff;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.28),
    0 8px 20px rgba(37, 99, 235, 0.28);
}

.login-title {
  margin: 0;
  font-size: 19px;
  font-weight: 650;
  letter-spacing: -0.02em;
  line-height: 1.25;
}

.login-subtitle {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: var(--text-secondary);
}

.login-form,
.totp-setup {
  display: flex;
  flex-direction: column;
  gap: 15px;
}

.totp-input {
  letter-spacing: 0.22em;
  font-size: 14px;
  font-weight: 600;
}

.login-submit-btn {
  height: 40px;
  margin-top: 4px;
  font-size: 14px;
}

.totp-secret-box {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px;
  border-radius: var(--radius-md);
  background: var(--bg-elevated);
  border: 1px solid var(--border-subtle);
}

.secret-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.qr-wrap {
  display: flex;
  justify-content: center;
  padding: 12px;
  background: #ffffff;
  border-radius: var(--radius-md);
  align-self: center;
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.14);
}

.login-foot {
  margin-top: 22px;
  padding-top: 14px;
  border-top: 1px solid var(--border-subtle);
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  font-size: 11.5px;
  color: var(--text-muted);
  flex-wrap: wrap;
}

@media (max-width: 600px) {
  .login-page {
    padding: calc(64px + env(safe-area-inset-top, 0px)) 14px calc(28px + env(safe-area-inset-bottom, 0px));
    justify-content: flex-start;
  }

  .login-topbar {
    padding: env(safe-area-inset-top, 0px) 14px 0;
    height: calc(54px + env(safe-area-inset-top, 0px));
  }

  .login-card {
    padding: 22px 18px 18px;
  }

  .login-submit-btn {
    height: 46px;
    font-size: 15px;
  }
}
</style>
