<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { apiClient, ApiError } from '@/api/client';
import type { OverviewResponse } from '@/types/api';
import { formatDateTime } from '@/utils/format';

const loading = ref(false);
const error = ref('');
const overview = ref<OverviewResponse | null>(null);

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

    <div v-if="error" class="alert alert-danger" style="margin-bottom: 16px">
      {{ error }}
    </div>

    <div v-if="loading && !overview" class="card empty-state">正在加载实时运营数据...</div>

    <div v-else-if="!overview" class="card empty-state">暂无数据</div>

    <template v-else>
      <div class="grid-kpis" style="margin-bottom: 16px">
        <div class="kpi-card">
          <div class="kpi-label">授权总数</div>
          <div class="kpi-value">{{ overview.total_licenses }}</div>
          <div class="kpi-meta tabular-nums">批次数量：{{ overview.total_batches }}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">已激活授权</div>
          <div class="kpi-value" style="color: var(--success)">
            {{ overview.licenses_by_status.active ?? 0 }}
          </div>
          <div class="kpi-meta tabular-nums">未使用：{{ overview.licenses_by_status.unused ?? 0 }}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">受限 / 失效授权</div>
          <div class="kpi-value" style="color: var(--warning)">
            {{
              (overview.licenses_by_status.disabled ?? 0) +
              (overview.licenses_by_status.revoked ?? 0) +
              (overview.licenses_by_status.expired ?? 0)
            }}
          </div>
          <div class="kpi-meta tabular-nums">
            禁用 {{ overview.licenses_by_status.disabled ?? 0 }} · 撤销
            {{ overview.licenses_by_status.revoked ?? 0 }} · 过期
            {{ overview.licenses_by_status.expired ?? 0 }}
          </div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">活跃绑定设备</div>
          <div class="kpi-value">{{ overview.active_devices }}</div>
          <div class="kpi-meta tabular-nums">已撤销设备：{{ overview.revoked_devices }}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">24 小时 API 请求</div>
          <div class="kpi-value">{{ overview.recent_24h_requests }}</div>
          <div class="kpi-meta tabular-nums">错误请求数：{{ overview.recent_24h_errors }}</div>
        </div>
      </div>

      <div class="overview-panels">
        <div class="card">
          <div class="card-header">
            <h2 class="card-title">最新版本与条款状态</h2>
          </div>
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

        <div class="card">
          <div class="card-header">
            <h2 class="card-title">快捷运营入口</h2>
          </div>
          <div class="quick-links">
            <RouterLink to="/batches" class="quick-link">
              <strong>批次与激活码管理</strong>
              <span>创建批次、一次性签发激活码、撤销/禁用/延期/换绑与脱敏 CSV 导出</span>
            </RouterLink>
            <RouterLink to="/activations" class="quick-link">
              <strong>激活时间线与设备</strong>
              <span>追踪同机恢复、重装恢复、换绑事件及撤销异常设备</span>
            </RouterLink>
            <RouterLink to="/releases" class="quick-link">
              <strong>版本更新管理</strong>
              <span>提交离线 Ed25519 签名更新清单并控制版本发布</span>
            </RouterLink>
            <RouterLink to="/terms" class="quick-link">
              <strong>用户条款管理</strong>
              <span>起草用户协议并在服务端签名发布，自动归档历史版本</span>
            </RouterLink>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.overview-panels {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
  gap: 16px;
}

.quick-links {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.quick-link {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-subtle);
  background: var(--bg-elevated);
  text-decoration: none;
  color: var(--text-primary);
  transition: border-color var(--transition-fast), background var(--transition-fast);
}

.quick-link:hover {
  background: var(--bg-hover);
  border-color: var(--border-default);
}

.quick-link span {
  font-size: 12px;
  color: var(--text-secondary);
}
</style>
