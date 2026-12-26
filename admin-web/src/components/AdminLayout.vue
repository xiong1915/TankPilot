<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useAuthStore } from '@/stores/auth';
import { useThemeStore } from '@/stores/theme';

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const theme = useThemeStore();

type NavIcon = 'overview' | 'batches' | 'devices' | 'audit' | 'releases' | 'terms';

interface NavItem {
  to: string;
  label: string;
  shortLabel: string;
  icon: NavIcon;
}

interface NavGroup {
  label: string;
  items: NavItem[];
}

const navGroups: NavGroup[] = [
  {
    label: '核心运营',
    items: [
      { to: '/', label: '运营总览', shortLabel: '总览', icon: 'overview' },
      { to: '/batches', label: '批次与激活码', shortLabel: '激活码', icon: 'batches' },
      { to: '/activations', label: '激活与设备', shortLabel: '设备', icon: 'devices' },
    ],
  },
  {
    label: '安全与发布',
    items: [
      { to: '/audit', label: '审计与 API 统计', shortLabel: '审计', icon: 'audit' },
      { to: '/releases', label: '版本更新管理', shortLabel: '版本', icon: 'releases' },
      { to: '/terms', label: '用户条款管理', shortLabel: '条款', icon: 'terms' },
    ],
  },
];

const allNavItems = navGroups.flatMap((g) => g.items);
const primaryMobileTabs = allNavItems.slice(0, 4);
const secondaryMobileItems = allNavItems.slice(4);

const mobileMoreOpen = ref(false);
const currentPath = computed(() => route.path);
const currentSectionLabel = computed(
  () => allNavItems.find((item) => item.to === currentPath.value)?.label ?? '管理控制台',
);
const isMoreActive = computed(() =>
  secondaryMobileItems.some((item) => item.to === currentPath.value),
);
const isHttps = computed(
  () => typeof window !== 'undefined' && window.location.protocol === 'https:',
);
const adminInitial = computed(() =>
  (auth.admin?.username || 'A').slice(0, 1).toUpperCase(),
);

watch(currentPath, () => {
  mobileMoreOpen.value = false;
});

async function handleLogout(): Promise<void> {
  mobileMoreOpen.value = false;
  await auth.logout();
  await router.replace('/login');
}
</script>

<template>
  <div class="admin-shell">
    <!-- Desktop Sidebar -->
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-mark" aria-hidden="true">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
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
        <div class="brand-text">
          <div class="brand-title">TankPilot</div>
          <div class="brand-sub">授权与运营控制台</div>
        </div>
      </div>

      <nav class="nav-groups" aria-label="主导航">
        <div v-for="group in navGroups" :key="group.label" class="nav-group">
          <div class="nav-group-label">{{ group.label }}</div>
          <div class="nav-list">
            <RouterLink
              v-for="item in group.items"
              :key="item.to"
              :to="item.to"
              class="nav-item"
              :class="{ active: currentPath === item.to }"
            >
              <span class="nav-icon" aria-hidden="true">
                <svg v-if="item.icon === 'overview'" width="16" height="16" viewBox="0 0 24 24" fill="none">
                  <rect x="3" y="3" width="7.5" height="7.5" rx="1.5" stroke="currentColor" stroke-width="1.8" />
                  <rect x="13.5" y="3" width="7.5" height="7.5" rx="1.5" stroke="currentColor" stroke-width="1.8" />
                  <rect x="3" y="13.5" width="7.5" height="7.5" rx="1.5" stroke="currentColor" stroke-width="1.8" />
                  <rect x="13.5" y="13.5" width="7.5" height="7.5" rx="1.5" stroke="currentColor" stroke-width="1.8" />
                </svg>
                <svg v-else-if="item.icon === 'batches'" width="16" height="16" viewBox="0 0 24 24" fill="none">
                  <path d="M15 7.5A4.5 4.5 0 1 0 11.4 11.9L4 19.3V21H6.5L8.2 19.3V17.5H10L11.7 15.8L12.6 14.9A4.5 4.5 0 0 0 15 7.5Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
                  <circle cx="15.5" cy="7.5" r="1.2" fill="currentColor" />
                </svg>
                <svg v-else-if="item.icon === 'devices'" width="16" height="16" viewBox="0 0 24 24" fill="none">
                  <rect x="3" y="4" width="18" height="12.5" rx="2" stroke="currentColor" stroke-width="1.8" />
                  <path d="M8.5 20H15.5M12 16.5V20" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
                </svg>
                <svg v-else-if="item.icon === 'audit'" width="16" height="16" viewBox="0 0 24 24" fill="none">
                  <path d="M4 19.5H20M6.5 16V11M12 16V6.5M17.5 16V9" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" />
                </svg>
                <svg v-else-if="item.icon === 'releases'" width="16" height="16" viewBox="0 0 24 24" fill="none">
                  <path d="M12 3L20 7.5V16.5L12 21L4 16.5V7.5L12 3Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
                  <path d="M4 7.5L12 12L20 7.5M12 12V21" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
                </svg>
                <svg v-else width="16" height="16" viewBox="0 0 24 24" fill="none">
                  <path d="M6.5 3.5H14.5L19 8V20.5H6.5V3.5Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
                  <path d="M14 3.5V8.5H19M9.5 12.5H15.5M9.5 16H13.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
                </svg>
              </span>
              <span>{{ item.label }}</span>
            </RouterLink>
          </div>
        </div>
      </nav>

      <div class="sidebar-footer">
        <div class="admin-card">
          <div class="admin-avatar">{{ adminInitial }}</div>
          <div class="admin-info">
            <div class="admin-name">{{ auth.admin?.username || '管理员' }}</div>
            <div class="admin-status">
              <span
                class="status-dot"
                :class="auth.isTotpEnabled || !auth.totpPolicyRequired ? 'dot-success' : 'dot-warning'"
              />
              <span>{{
                auth.isTotpEnabled
                  ? 'TOTP 已保护'
                  : auth.totpPolicyRequired
                    ? '未绑定 TOTP'
                    : '管理员已登录'
              }}</span>
            </div>
          </div>
        </div>
        <div class="footer-actions">
          <button
            type="button"
            class="btn btn-sm footer-btn"
            @click="theme.toggle()"
            :title="theme.mode === 'dark' ? '切换浅色外观' : '切换深色外观'"
          >
            <svg v-if="theme.mode === 'dark'" width="14" height="14" viewBox="0 0 24 24" fill="none">
              <circle cx="12" cy="12" r="4.5" stroke="currentColor" stroke-width="1.8" />
              <path d="M12 2.5V5M12 19V21.5M4.9 4.9L6.7 6.7M17.3 17.3L19.1 19.1M2.5 12H5M19 12H21.5M4.9 19.1L6.7 17.3M17.3 6.7L19.1 4.9" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
            </svg>
            <svg v-else width="14" height="14" viewBox="0 0 24 24" fill="none">
              <path d="M20 14.5A8.5 8.5 0 1 1 9.5 4A6.8 6.8 0 0 0 20 14.5Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
            </svg>
            <span>{{ theme.mode === 'dark' ? '浅色模式' : '深色模式' }}</span>
          </button>
          <button type="button" class="btn btn-sm btn-ghost" @click="handleLogout">
            退出登录
          </button>
        </div>
      </div>
    </aside>

    <!-- Main Workspace Column -->
    <div class="workspace-col">
      <header class="topbar">
        <div class="topbar-left">
          <div class="mobile-brand-mark" aria-hidden="true">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none">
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
          <span class="topbar-crumb-root">TankPilot</span>
          <span class="topbar-crumb-sep">/</span>
          <span class="topbar-crumb-current">{{ currentSectionLabel }}</span>
        </div>

        <div class="topbar-right">
          <span class="env-pill desktop-only" :class="isHttps ? 'env-prod' : 'env-dev'">
            <span class="status-dot" :class="isHttps ? 'dot-success' : 'dot-info'" />
            {{ isHttps ? 'HTTPS 生产环境' : '本地联调环境' }}
          </span>
          <span v-if="auth.isTotpEnabled" class="badge badge-success desktop-only">TOTP 已启用</span>
          <span v-else-if="auth.totpPolicyRequired" class="badge badge-warning desktop-only">未绑定 TOTP</span>
          <button
            type="button"
            class="icon-btn mobile-only"
            @click="theme.toggle()"
            :aria-label="theme.mode === 'dark' ? '切换浅色外观' : '切换深色外观'"
          >
            <svg v-if="theme.mode === 'dark'" width="18" height="18" viewBox="0 0 24 24" fill="none">
              <circle cx="12" cy="12" r="4.5" stroke="currentColor" stroke-width="1.8" />
              <path d="M12 2.5V5M12 19V21.5M4.9 4.9L6.7 6.7M17.3 17.3L19.1 19.1M2.5 12H5M19 12H21.5M4.9 19.1L6.7 17.3M17.3 6.7L19.1 4.9" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
            </svg>
            <svg v-else width="18" height="18" viewBox="0 0 24 24" fill="none">
              <path d="M20 14.5A8.5 8.5 0 1 1 9.5 4A6.8 6.8 0 0 0 20 14.5Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
            </svg>
          </button>
        </div>
      </header>

      <main class="main-content">
        <div v-if="auth.totpSetupRequired" class="totp-banner alert alert-warning">
          <div class="totp-banner-text">
            <strong>安全策略提醒：</strong>
            当前管理员尚未启用 TOTP 双因素认证，受策略限制的部分管理接口可能返回拒绝。
          </div>
          <RouterLink to="/login?step=totp-setup" class="btn btn-sm btn-warning" style="text-decoration: none">
            立即绑定 TOTP
          </RouterLink>
        </div>
        <slot />
      </main>
    </div>

    <!-- Mobile Fixed Bottom Navigation -->
    <nav class="mobile-bottom-nav" aria-label="移动端底部导航">
      <RouterLink
        v-for="item in primaryMobileTabs"
        :key="item.to"
        :to="item.to"
        class="mobile-tab"
        :class="{ active: currentPath === item.to }"
      >
        <span class="mobile-tab-icon" aria-hidden="true">
          <svg v-if="item.icon === 'overview'" width="20" height="20" viewBox="0 0 24 24" fill="none">
            <rect x="3" y="3" width="7.5" height="7.5" rx="1.5" stroke="currentColor" stroke-width="1.9" />
            <rect x="13.5" y="3" width="7.5" height="7.5" rx="1.5" stroke="currentColor" stroke-width="1.9" />
            <rect x="3" y="13.5" width="7.5" height="7.5" rx="1.5" stroke="currentColor" stroke-width="1.9" />
            <rect x="13.5" y="13.5" width="7.5" height="7.5" rx="1.5" stroke="currentColor" stroke-width="1.9" />
          </svg>
          <svg v-else-if="item.icon === 'batches'" width="20" height="20" viewBox="0 0 24 24" fill="none">
            <path d="M15 7.5A4.5 4.5 0 1 0 11.4 11.9L4 19.3V21H6.5L8.2 19.3V17.5H10L11.7 15.8L12.6 14.9A4.5 4.5 0 0 0 15 7.5Z" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round" />
            <circle cx="15.5" cy="7.5" r="1.2" fill="currentColor" />
          </svg>
          <svg v-else-if="item.icon === 'devices'" width="20" height="20" viewBox="0 0 24 24" fill="none">
            <rect x="3" y="4" width="18" height="12.5" rx="2" stroke="currentColor" stroke-width="1.9" />
            <path d="M8.5 20H15.5M12 16.5V20" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" />
          </svg>
          <svg v-else width="20" height="20" viewBox="0 0 24 24" fill="none">
            <path d="M4 19.5H20M6.5 16V11M12 16V6.5M17.5 16V9" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
          </svg>
        </span>
        <span class="mobile-tab-label">{{ item.shortLabel }}</span>
      </RouterLink>

      <button
        type="button"
        class="mobile-tab"
        :class="{ active: isMoreActive || mobileMoreOpen }"
        @click="mobileMoreOpen = !mobileMoreOpen"
      >
        <span class="mobile-tab-icon" aria-hidden="true">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
            <circle cx="6" cy="12" r="1.7" fill="currentColor" />
            <circle cx="12" cy="12" r="1.7" fill="currentColor" />
            <circle cx="18" cy="12" r="1.7" fill="currentColor" />
          </svg>
        </span>
        <span class="mobile-tab-label">更多</span>
      </button>
    </nav>

    <!-- Mobile Slide-up More Sheet -->
    <div
      v-if="mobileMoreOpen"
      class="mobile-sheet-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="更多功能与账户菜单"
      @click.self="mobileMoreOpen = false"
    >
      <div class="mobile-sheet">
        <div class="sheet-handle" />
        <div class="sheet-header">
          <div class="admin-card" style="flex: 1">
            <div class="admin-avatar">{{ adminInitial }}</div>
            <div class="admin-info">
              <div class="admin-name">{{ auth.admin?.username || '管理员' }}</div>
              <div class="admin-status">
                <span
                  class="status-dot"
                  :class="auth.isTotpEnabled || !auth.totpPolicyRequired ? 'dot-success' : 'dot-warning'"
                />
                <span>{{
                  auth.isTotpEnabled
                    ? 'TOTP 已保护'
                    : auth.totpPolicyRequired
                      ? '未绑定 TOTP'
                      : '管理员已登录'
                }}</span>
                <span>·</span>
                <span>{{ isHttps ? 'HTTPS 生产' : '本地联调' }}</span>
              </div>
            </div>
          </div>
        </div>

        <div class="sheet-section-label">发布与合规</div>
        <div class="sheet-links">
          <RouterLink
            v-for="item in secondaryMobileItems"
            :key="item.to"
            :to="item.to"
            class="sheet-link"
            :class="{ active: currentPath === item.to }"
            @click="mobileMoreOpen = false"
          >
            <span class="nav-icon" aria-hidden="true">
              <svg v-if="item.icon === 'releases'" width="18" height="18" viewBox="0 0 24 24" fill="none">
                <path d="M12 3L20 7.5V16.5L12 21L4 16.5V7.5L12 3Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
                <path d="M4 7.5L12 12L20 7.5M12 12V21" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
              </svg>
              <svg v-else width="18" height="18" viewBox="0 0 24 24" fill="none">
                <path d="M6.5 3.5H14.5L19 8V20.5H6.5V3.5Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
                <path d="M14 3.5V8.5H19M9.5 12.5H15.5M9.5 16H13.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
              </svg>
            </span>
            <span style="flex: 1">{{ item.label }}</span>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" style="color: var(--text-muted)">
              <path d="M9 6L15 12L9 18" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
            </svg>
          </RouterLink>
        </div>

        <div class="sheet-actions">
          <button type="button" class="btn sheet-action-btn" @click="theme.toggle()">
            {{ theme.mode === 'dark' ? '切换浅色外观' : '切换深色外观' }}
          </button>
          <button type="button" class="btn btn-danger sheet-action-btn" @click="handleLogout">
            退出登录
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.admin-shell {
  min-height: 100vh;
  display: grid;
  grid-template-columns: 252px minmax(0, 1fr);
}

.sidebar {
  position: sticky;
  top: 0;
  height: 100vh;
  background: var(--bg-sidebar);
  border-right: 1px solid var(--border-subtle);
  padding: 18px 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 20px;
  overflow-y: auto;
}

.brand {
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 4px 8px;
}

.brand-mark,
.mobile-brand-mark {
  border-radius: 9px;
  background: linear-gradient(155deg, var(--accent) 0%, #1d4ed8 100%);
  color: #ffffff;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.28),
    0 4px 12px rgba(37, 99, 235, 0.28);
}

.brand-mark {
  width: 34px;
  height: 34px;
}

.mobile-brand-mark {
  display: none;
  width: 28px;
  height: 28px;
  border-radius: 7px;
}

.brand-text {
  min-width: 0;
}

.brand-title {
  font-weight: 650;
  font-size: 15px;
  letter-spacing: -0.015em;
  line-height: 1.25;
}

.brand-sub {
  font-size: 11.5px;
  color: var(--text-muted);
  margin-top: 1px;
}

.nav-groups {
  display: flex;
  flex-direction: column;
  gap: 18px;
  flex: 1;
}

.nav-group {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.nav-group-label {
  padding: 0 10px;
  font-size: 11.5px;
  font-weight: 500;
  color: var(--text-muted);
}

.nav-list {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.nav-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 11px;
  border-radius: var(--radius-sm);
  color: var(--text-secondary);
  text-decoration: none;
  font-size: 13.5px;
  font-weight: 500;
  transition: background var(--transition-fast), color var(--transition-fast);
}

.nav-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  opacity: 0.78;
  flex-shrink: 0;
}

.nav-item:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}

.nav-item:hover .nav-icon {
  opacity: 1;
}

.nav-item.active {
  background: var(--accent-soft);
  color: var(--accent-fg);
}

.nav-item.active .nav-icon {
  opacity: 1;
}

.nav-item.active::before {
  content: '';
  position: absolute;
  left: 0;
  top: 7px;
  bottom: 7px;
  width: 3px;
  border-radius: 0 3px 3px 0;
  background: var(--accent);
}

.sidebar-footer {
  border-top: 1px solid var(--border-subtle);
  padding-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.admin-card {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 9px;
  border-radius: var(--radius-md);
  background: var(--bg-elevated);
  border: 1px solid var(--border-subtle);
}

.admin-avatar {
  width: 32px;
  height: 32px;
  border-radius: 8px;
  background: var(--accent-soft);
  color: var(--accent-fg);
  border: 1px solid rgba(59, 130, 246, 0.24);
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 650;
  font-size: 13px;
  flex-shrink: 0;
}

.admin-info {
  min-width: 0;
  flex: 1;
}

.admin-name {
  font-size: 13px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.admin-status {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  color: var(--text-muted);
  margin-top: 1px;
}

.status-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  flex-shrink: 0;
}

.dot-success {
  background: var(--success);
}

.dot-warning {
  background: var(--warning);
}

.dot-info {
  background: var(--info);
}

.footer-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.footer-btn {
  flex: 1;
}

.workspace-col {
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  height: 54px;
  padding: 0 32px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background: color-mix(in srgb, var(--bg-canvas) 84%, transparent);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--border-subtle);
}

.topbar-left {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  min-width: 0;
}

.topbar-crumb-root {
  color: var(--text-muted);
  font-weight: 500;
}

.topbar-crumb-sep {
  color: var(--border-strong);
}

.topbar-crumb-current {
  color: var(--text-primary);
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.topbar-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}

.env-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
  border: 1px solid var(--border-subtle);
  background: var(--bg-surface);
  color: var(--text-secondary);
}

.icon-btn {
  width: 38px;
  height: 38px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-default);
  background: var(--bg-surface);
  color: var(--text-primary);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}

.mobile-only {
  display: none;
}

.main-content {
  padding: 26px 32px 44px;
  max-width: 1420px;
  width: 100%;
  margin: 0 auto;
}

.totp-banner {
  margin-bottom: 18px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.totp-banner-text {
  flex: 1;
  min-width: 220px;
}

/* Mobile Bottom Nav & Slide-up Sheet (hidden on desktop) */
.mobile-bottom-nav {
  display: none;
}

.mobile-sheet-backdrop {
  position: fixed;
  inset: 0;
  z-index: 900;
  background: rgba(4, 7, 13, 0.65);
  backdrop-filter: blur(6px);
  -webkit-backdrop-filter: blur(6px);
  display: flex;
  align-items: flex-end;
  justify-content: center;
}

.mobile-sheet {
  width: 100%;
  max-width: 560px;
  background: var(--bg-surface);
  border-top: 1px solid var(--border-default);
  border-radius: 20px 20px 0 0;
  padding: 10px 18px calc(18px + env(safe-area-inset-bottom, 0px));
  box-shadow: var(--shadow-modal);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.sheet-handle {
  width: 38px;
  height: 4px;
  border-radius: 999px;
  background: var(--border-strong);
  margin: 0 auto 2px;
}

.sheet-header {
  display: flex;
  align-items: center;
}

.sheet-section-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-muted);
  padding: 0 2px;
}

.sheet-links {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sheet-link {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 13px 14px;
  border-radius: var(--radius-md);
  background: var(--bg-elevated);
  border: 1px solid var(--border-subtle);
  color: var(--text-primary);
  text-decoration: none;
  font-size: 14.5px;
  font-weight: 500;
}

.sheet-link.active {
  background: var(--accent-soft);
  border-color: rgba(59, 130, 246, 0.28);
  color: var(--accent-fg);
}

.sheet-actions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  padding-top: 6px;
}

.sheet-action-btn {
  height: 44px;
  font-size: 14px;
}

@media (max-width: 920px) {
  .admin-shell {
    grid-template-columns: 1fr;
  }

  .sidebar {
    display: none;
  }

  .desktop-only {
    display: none;
  }

  .mobile-only {
    display: inline-flex;
  }

  .mobile-brand-mark {
    display: flex;
  }

  .topbar-crumb-root,
  .topbar-crumb-sep {
    display: none;
  }

  .topbar {
    height: calc(54px + env(safe-area-inset-top, 0px));
    padding: env(safe-area-inset-top, 0px) 16px 0;
  }

  .topbar-crumb-current {
    font-size: 15.5px;
  }

  .main-content {
    padding: 16px 14px calc(86px + env(safe-area-inset-bottom, 0px));
  }

  .mobile-bottom-nav {
    position: fixed;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 800;
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    align-items: stretch;
    background: color-mix(in srgb, var(--bg-sidebar) 92%, transparent);
    backdrop-filter: blur(16px);
    -webkit-backdrop-filter: blur(16px);
    border-top: 1px solid var(--border-subtle);
    padding: 6px 4px calc(6px + env(safe-area-inset-bottom, 0px));
  }

  .mobile-tab {
    appearance: none;
    border: none;
    background: transparent;
    color: var(--text-muted);
    text-decoration: none;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 3px;
    padding: 4px 2px;
    min-height: 48px;
    border-radius: var(--radius-sm);
    cursor: pointer;
    -webkit-tap-highlight-color: transparent;
    transition: color var(--transition-fast);
  }

  .mobile-tab.active {
    color: var(--accent-fg);
  }

  .mobile-tab-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    height: 22px;
  }

  .mobile-tab-label {
    font-size: 11px;
    font-weight: 500;
    line-height: 1.1;
  }
}
</style>
