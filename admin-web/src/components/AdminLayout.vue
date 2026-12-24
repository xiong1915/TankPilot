<script setup lang="ts">
import { computed } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useAuthStore } from '@/stores/auth';
import { useThemeStore } from '@/stores/theme';

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const theme = useThemeStore();

const navItems = [
  { to: '/', label: '运营总览' },
  { to: '/batches', label: '批次与激活码' },
  { to: '/activations', label: '激活与设备' },
  { to: '/audit', label: '审计与 API 统计' },
  { to: '/releases', label: '版本更新管理' },
  { to: '/terms', label: '用户条款管理' },
];

const currentPath = computed(() => route.path);

async function handleLogout(): Promise<void> {
  await auth.logout();
  await router.replace('/login');
}
</script>

<template>
  <div class="admin-shell">
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-mark">TP</div>
        <div>
          <div class="brand-title">TankPilot</div>
          <div class="brand-sub">授权与运营后台</div>
        </div>
      </div>

      <nav class="nav-list" aria-label="主导航">
        <RouterLink
          v-for="item in navItems"
          :key="item.to"
          :to="item.to"
          class="nav-item"
          :class="{ active: currentPath === item.to }"
        >
          {{ item.label }}
        </RouterLink>
      </nav>

      <div class="sidebar-footer">
        <div class="admin-pill">
          <div class="admin-name">{{ auth.admin?.username || '管理员' }}</div>
          <span v-if="auth.isTotpEnabled" class="badge badge-success">TOTP 已启用</span>
          <span v-else class="badge badge-warning">未绑定 TOTP</span>
        </div>
        <div class="footer-actions">
          <button type="button" class="btn btn-sm" @click="theme.toggle()">
            {{ theme.mode === 'dark' ? '浅色模式' : '深色模式' }}
          </button>
          <button type="button" class="btn btn-sm btn-ghost" @click="handleLogout">
            退出登录
          </button>
        </div>
      </div>
    </aside>

    <main class="main-content">
      <div v-if="auth.totpSetupRequired" class="alert alert-warning" style="margin-bottom: 16px; display: flex; align-items: center; justify-content: space-between; gap: 12px">
        <span>当前管理员尚未启用 TOTP 双因素认证，受策略限制的部分管理接口可能返回拒绝。</span>
        <RouterLink to="/login?step=totp-setup" class="btn btn-sm btn-warning" style="text-decoration: none">
          立即绑定 TOTP
        </RouterLink>
      </div>
      <slot />
    </main>
  </div>
</template>

<style scoped>
.admin-shell {
  min-height: 100vh;
  display: grid;
  grid-template-columns: 236px minmax(0, 1fr);
}

.sidebar {
  background: var(--bg-surface);
  border-right: 1px solid var(--border-subtle);
  padding: 18px 14px;
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 4px 6px;
}

.brand-mark {
  width: 30px;
  height: 30px;
  border-radius: var(--radius-sm);
  background: var(--accent);
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 700;
  font-size: 13px;
  letter-spacing: 0.03em;
}

.brand-title {
  font-weight: 600;
  font-size: 14px;
}

.brand-sub {
  font-size: 11.5px;
  color: var(--text-muted);
}

.nav-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex: 1;
}

.nav-item {
  display: flex;
  align-items: center;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  color: var(--text-secondary);
  text-decoration: none;
  font-size: 13.5px;
  font-weight: 500;
  transition: background var(--transition-fast), color var(--transition-fast);
}

.nav-item:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}

.nav-item.active {
  background: var(--accent-soft);
  color: var(--accent);
}

.sidebar-footer {
  border-top: 1px solid var(--border-subtle);
  padding-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.admin-pill {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.admin-name {
  font-size: 13px;
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
}

.footer-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.main-content {
  padding: 24px 28px;
  max-width: 1440px;
  width: 100%;
}

@media (max-width: 900px) {
  .admin-shell {
    grid-template-columns: 1fr;
  }

  .sidebar {
    border-right: none;
    border-bottom: 1px solid var(--border-subtle);
  }

  .nav-list {
    flex-direction: row;
    flex-wrap: wrap;
  }

  .main-content {
    padding: 16px;
  }
}
</style>
