<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { apiClient, ApiError } from '@/api/client';
import type { OverviewResponse } from '@/types/api';
import { formatDateTime } from '@/utils/format';

const loading = ref(false);
const error = ref('');
const overview = ref<OverviewResponse | null>(null);

const activeCount = computed(() => overview.value?.licenses_by_status.active ?? 0);
const unusedCount = computed(() => overview.value?.licenses_by_status.unused ?? 0);
const restrictedCount = computed(() => {
  const s = overview.value?.licenses_by_status;
  if (!s) return 0;
  return (s.disabled ?? 0) + (s.revoked ?? 0) + (s.expired ?? 0);
});

const licenseSegments = computed(() => {
  const total = overview.value?.total_licenses ?? 0;
  if (total <= 0) {
    return { activePct: 0, unusedPct: 0, restrictedPct: 0 };
  }
  return {
    activePct: Math.round((activeCount.value / total) * 100),
    unusedPct: Math.round((unusedCount.value / total) * 100),
    restrictedPct: Math.max(
      0,
      100 -
        Math.round((activeCount.value / total) * 100) -
        Math.round((unusedCount.value / total) * 100),
    ),
  };
});

async function loadOverview(): Promise<void> {
  loading.value = true;
  error.value = '';
  try {
    overview.value = await apiClient.getOverview();
  } catch (err) {
    error.value = err instanceof ApiError ? err.message : '加载总览数据失败。';
  } finally {
    loading.value = false;
  }
}

onMounted(loadOverview);
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1 class="page-title">运营总览</h1>
        <p class="page-subtitle">实时查看授权状态分布、在线设备、24 小时 API 流量与发布状态</p>
      </div>
      <div class="toolbar">
        <button type="button" class="btn" :disabled="loading" @click="loadOverview">
          {{ loading ? '刷新中...' : '刷新数据' }}
        </button>
        <RouterLink to="/batches" class="btn btn-primary" style="text-decoration: none">
          生成激活码
        </RouterLink>
      </div>
    </div>

    <div v-if="error" class="alert alert-danger" style="margin-bottom: 18px">
      {{ error }}
    </div>

    <div v-if="loading && !overview" class="card empty-state">正在加载实时运营数据...</div>

    <div v-else-if="!overview" class="card empty-state">暂无数据</div>

    <template v-else>
      <div class="grid-kpis" style="margin-bottom: 18px">
        <div class="kpi-card">
          <div class="kpi-label">
            <span>授权总数</span>
            <span class="kpi-dot kpi-dot-accent" />
          </div>
          <div class="kpi-value">{{ overview.total_licenses }}</div>
          <div class="kpi-meta tabular-nums">批次数量：{{ overview.total_batches }}</div>
        </div>

        <div class="kpi-card">
          <div class="kpi-label">
            <span>已激活授权</span>
            <span class="kpi-dot kpi-dot-success" />
          </div>
          <div class="kpi-value" style="color: var(--success-fg)">
            {{ activeCount }}
          </div>
          <div class="kpi-meta tabular-nums">未使用：{{ unusedCount }}</div>
        </div>

        <div class="kpi-card">
          <div class="kpi-label">
            <span>受限 / 失效授权</span>
            <span class="kpi-dot kpi-dot-warning" />
          </div>
          <div class="kpi-value" style="color: var(--warning-fg)">
            {{ restrictedCount }}
          </div>
          <div class="kpi-meta tabular-nums">
            禁用 {{ overview.licenses_by_status.disabled ?? 0 }} / 撤销
            {{ overview.licenses_by_status.revoked ?? 0 }} / 过期
            {{ overview.licenses_by_status.expired ?? 0 }}
          </div>
        </div>

        <div class="kpi-card">
          <div class="kpi-label">
            <span>活跃绑定设备</span>
            <span class="kpi-dot kpi-dot-info" />
          </div>
          <div class="kpi-value">{{ overview.active_devices }}</div>
          <div class="kpi-meta tabular-nums">已撤销设备：{{ overview.revoked_devices }}</div>
        </div>

        <div class="kpi-card">
          <div class="kpi-label">
            <span>24 小时 API 请求</span>
            <span
              class="kpi-dot"
              :class="overview.recent_24h_errors > 0 ? 'kpi-dot-danger' : 'kpi-dot-success'"
            />
          </div>
          <div class="kpi-value">{{ overview.recent_24h_requests }}</div>
          <div class="kpi-meta tabular-nums">错误请求数：{{ overview.recent_24h_errors }}</div>
        </div>
      </div>

      <section class="card allocation-card" style="margin-bottom: 18px">
        <div class="allocation-head">
          <div>
            <h2 class="card-title">授权池分布</h2>
            <p class="allocation-sub">按当前有效激活、待核销库存与受限失效状态实时汇总</p>
          </div>
          <div class="allocation-legend tabular-nums">
            <span class="legend-item">
              <i class="legend-swatch swatch-active" />已激活 {{ activeCount }}
            </span>
            <span class="legend-item">
              <i class="legend-swatch swatch-unused" />未使用 {{ unusedCount }}
            </span>
            <span class="legend-item">
              <i class="legend-swatch swatch-restricted" />受限/失效 {{ restrictedCount }}
            </span>
          </div>
        </div>
        <div class="allocation-track" role="img" aria-label="授权状态分布条">
          <template v-if="overview.total_licenses > 0">
            <div
              v-if="activeCount > 0"
              class="allocation-seg seg-active"
              :style="{ width: `${licenseSegments.activePct}%` }"
            />
            <div
              v-if="unusedCount > 0"
              class="allocation-seg seg-unused"
              :style="{ width: `${licenseSegments.unusedPct}%` }"
            />
            <div
              v-if="restrictedCount > 0"
              class="allocation-seg seg-restricted"
              :style="{ width: `${licenseSegments.restrictedPct}%` }"
            />
          </template>
          <div v-else class="allocation-empty">暂无已签发授权，点击右上角「生成激活码」开始创建首批授权</div>
        </div>
      </section>

      <div class="overview-panels">
        <div class="card">
          <div class="card-header">
            <h2 class="card-title">最新版本与条款状态</h2>
          </div>
          <div class="table-wrap">
            <table class="data-table">
              <tbody>
                <tr>
                  <td style="color: var(--text-secondary)">当前已发布用户条款</td>
                  <td class="tabular-nums">
                    <span v-if="overview.published_terms_version" class="badge badge-success">
                      v{{ overview.published_terms_version }}
                    </span>
                    <span v-else class="badge badge-neutral">暂无数据</span>
                  </td>
                </tr>
                <tr>
                  <td style="color: var(--text-secondary)">最新稳定版 (stable)</td>
                  <td class="tabular-nums">
                    <template v-if="overview.latest_releases?.stable">
                      <span class="badge badge-accent">{{ overview.latest_releases.stable.version }}</span>
                      <span style="margin-left: 8px; color: var(--text-muted); font-size: 12px">
                        {{ formatDateTime(overview.latest_releases.stable.published_at) }}
                      </span>
                    </template>
                    <span v-else style="color: var(--text-muted)">暂无数据</span>
                  </td>
                </tr>
                <tr>
                  <td style="color: var(--text-secondary)">最新测试版 (beta)</td>
                  <td class="tabular-nums">
                    <template v-if="overview.latest_releases?.beta">
                      <span class="badge badge-info">{{ overview.latest_releases.beta.version }}</span>
                      <span style="margin-left: 8px; color: var(--text-muted); font-size: 12px">
                        {{ formatDateTime(overview.latest_releases.beta.published_at) }}
                      </span>
                    </template>
                    <span v-else style="color: var(--text-muted)">暂无数据</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <h2 class="card-title">快捷运营入口</h2>
          </div>
          <div class="quick-links">
            <RouterLink to="/batches" class="quick-link">
              <div class="quick-link-body">
                <strong>批次与激活码管理</strong>
                <span>创建批次、一次性签发激活码、撤销/禁用/延期/换绑与脱敏 CSV 导出</span>
              </div>
              <svg class="quick-arrow" width="16" height="16" viewBox="0 0 24 24" fill="none">
                <path d="M9 6L15 12L9 18" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </RouterLink>
            <RouterLink to="/activations" class="quick-link">
              <div class="quick-link-body">
                <strong>激活时间线与设备</strong>
                <span>追踪同机恢复、重装恢复、换绑事件及撤销异常设备</span>
              </div>
              <svg class="quick-arrow" width="16" height="16" viewBox="0 0 24 24" fill="none">
                <path d="M9 6L15 12L9 18" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </RouterLink>
            <RouterLink to="/releases" class="quick-link">
              <div class="quick-link-body">
                <strong>版本更新管理</strong>
                <span>提交离线 Ed25519 签名更新清单并控制版本发布</span>
              </div>
              <svg class="quick-arrow" width="16" height="16" viewBox="0 0 24 24" fill="none">
                <path d="M9 6L15 12L9 18" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </RouterLink>
            <RouterLink to="/terms" class="quick-link">
              <div class="quick-link-body">
                <strong>用户条款管理</strong>
                <span>起草用户协议并在服务端签名发布，自动归档历史版本</span>
              </div>
              <svg class="quick-arrow" width="16" height="16" viewBox="0 0 24 24" fill="none">
                <path d="M9 6L15 12L9 18" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </RouterLink>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.kpi-dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
}

.kpi-dot-accent {
  background: var(--accent);
}

.kpi-dot-success {
  background: var(--success);
}

.kpi-dot-warning {
  background: var(--warning);
}

.kpi-dot-danger {
  background: var(--danger);
}

.kpi-dot-info {
  background: var(--info);
}

.allocation-card {
  padding: 18px 22px;
}

.allocation-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 14px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}

.allocation-sub {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: var(--text-muted);
}

.allocation-legend {
  display: flex;
  align-items: center;
  gap: 16px;
  font-size: 12.5px;
  color: var(--text-secondary);
  flex-wrap: wrap;
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.legend-swatch {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 3px;
}

.swatch-active {
  background: var(--success);
}

.swatch-unused {
  background: var(--accent);
}

.swatch-restricted {
  background: var(--warning);
}

.allocation-track {
  display: flex;
  width: 100%;
  min-height: 10px;
  border-radius: 999px;
  overflow: hidden;
  background: var(--bg-hover);
  gap: 2px;
}

.allocation-seg {
  height: 10px;
  min-width: 6px;
  transition: width var(--transition-med);
}

.seg-active {
  background: var(--success);
}

.seg-unused {
  background: var(--accent);
}

.seg-restricted {
  background: var(--warning);
}

.allocation-empty {
  width: 100%;
  padding: 8px 14px;
  font-size: 12.5px;
  color: var(--text-muted);
}

.overview-panels {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(360px, 100%), 1fr));
  gap: 18px;
}

@media (max-width: 768px) {
  .allocation-card {
    padding: 15px 14px;
  }

  .allocation-legend {
    gap: 10px 14px;
    font-size: 12px;
  }

  .overview-panels {
    gap: 14px;
  }

  .quick-link {
    padding: 14px;
  }
}

.quick-links {
  display: grid;
  grid-template-columns: 1fr;
  gap: 10px;
}

.quick-link {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 13px 15px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-subtle);
  background: var(--bg-elevated);
  text-decoration: none;
  color: var(--text-primary);
  transition:
    border-color var(--transition-fast),
    background var(--transition-fast);
}

.quick-link:hover {
  background: var(--bg-hover);
  border-color: var(--border-strong);
}

.quick-link-body {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.quick-link-body strong {
  font-size: 13.5px;
  font-weight: 600;
}

.quick-link-body span {
  font-size: 12px;
  color: var(--text-secondary);
}

.quick-arrow {
  color: var(--text-muted);
  flex-shrink: 0;
  transition: transform var(--transition-fast), color var(--transition-fast);
}

.quick-link:hover .quick-arrow {
  color: var(--accent-fg);
  transform: translateX(2px);
}
</style>
