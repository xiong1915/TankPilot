<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import { apiClient, ApiError } from '@/api/client';
import type { ApiMetricRecord, AuditLogRecord } from '@/types/api';
import { formatDateTime } from '@/utils/format';

// Audit logs
const logs = ref<AuditLogRecord[]>([]);
const logsTotal = ref(0);
const logsPage = ref(1);
const logsLoading = ref(false);
const logsError = ref('');
const logFilters = reactive({
  actor_type: '',
  action: '',
});

// Metrics
const hours = ref(24);
const metrics = ref<ApiMetricRecord[]>([]);
const metricsSummary = ref<{
  total_requests: number;
  by_status: Record<string, number>;
  by_route: Record<string, number>;
} | null>(null);
const metricsLoading = ref(false);
const metricsError = ref('');

async function loadAuditLogs(page = logsPage.value): Promise<void> {
  logsLoading.value = true;
  logsError.value = '';
  logsPage.value = page;
  try {
    const res = await apiClient.getAuditLogs({
      actor_type: logFilters.actor_type || undefined,
      action: logFilters.action.trim() || undefined,
      page,
      page_size: 20,
    });
    logs.value = res.items;
    logsTotal.value = res.total;
  } catch (err) {
    logsError.value = err instanceof ApiError ? err.message : '加载审计日志失败。';
  } finally {
    logsLoading.value = false;
  }
}

async function loadMetrics(): Promise<void> {
  metricsLoading.value = true;
  metricsError.value = '';
  try {
    const res = await apiClient.getMetrics({ hours: hours.value });
    metrics.value = res.items;
    metricsSummary.value = res.summary;
  } catch (err) {
    metricsError.value = err instanceof ApiError ? err.message : '加载 API 统计失败。';
  } finally {
    metricsLoading.value = false;
  }
}

function statusBadgeClass(code: number): string {
  if (code >= 500) return 'badge badge-danger';
  if (code >= 400) return 'badge badge-warning';
  return 'badge badge-success';
}

onMounted(async () => {
  await Promise.all([loadAuditLogs(1), loadMetrics()]);
});
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1 class="page-title">审计日志与 API 调用统计</h1>
        <p class="page-subtitle">敏感响应体（如明文激活码生成结果）已被服务端日志抑制策略严格过滤</p>
      </div>
    </div>

    <!-- Hourly API Metrics -->
    <section class="card" style="margin-bottom: 18px">
      <div class="card-header">
        <h2 class="card-title">按小时 API 路由与状态码统计</h2>
        <div class="toolbar">
          <select v-model.number="hours" class="select" style="width: 140px" @change="loadMetrics">
            <option :value="24">近 24 小时</option>
            <option :value="72">近 72 小时</option>
            <option :value="168">近 7 天</option>
          </select>
          <button type="button" class="btn btn-sm" @click="loadMetrics">刷新</button>
        </div>
      </div>

      <div v-if="metricsError" class="alert alert-danger" style="margin-bottom: 12px">{{ metricsError }}</div>

      <div v-if="metricsSummary" class="grid-kpis" style="margin-bottom: 14px">
        <div class="kpi-card">
          <div class="kpi-label">统计区间总请求</div>
          <div class="kpi-value">{{ metricsSummary.total_requests }}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">状态码分布</div>
          <div style="display: flex; flex-wrap: wrap; gap: 6px; margin-top: 4px">
            <span
              v-for="(cnt, code) in metricsSummary.by_status"
              :key="code"
              class="badge badge-neutral tabular-nums"
            >
              {{ code }}: {{ cnt }}
            </span>
            <span v-if="Object.keys(metricsSummary.by_status).length === 0" style="color: var(--text-muted)">
              暂无数据
            </span>
          </div>
        </div>
      </div>

      <div v-if="metricsLoading" class="empty-state">加载中...</div>
      <div v-else-if="metrics.length === 0" class="empty-state">暂无数据</div>
      <div v-else class="table-wrap mobile-cards">
        <table class="data-table">
          <thead>
            <tr>
              <th>小时分桶 (UTC)</th>
              <th>路由</th>
              <th>HTTP 状态码</th>
              <th>调用次数</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(m, idx) in metrics" :key="`${m.bucket_hour}-${m.route}-${m.status_code}-${idx}`">
              <td data-label="小时分桶" class="mono tabular-nums">{{ m.bucket_hour }}</td>
              <td data-label="路由" class="mono">{{ m.route }}</td>
              <td data-label="状态码">
                <span :class="statusBadgeClass(m.status_code)" class="tabular-nums">{{ m.status_code }}</span>
              </td>
              <td data-label="调用次数" class="tabular-nums">{{ m.count }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- Audit Logs -->
    <section class="card">
      <div class="card-header">
        <h2 class="card-title">安全审计日志</h2>
        <div class="toolbar">
          <select v-model="logFilters.actor_type" class="select" style="width: 140px" @change="loadAuditLogs(1)">
            <option value="">全部操作主体</option>
            <option value="admin">管理员 (admin)</option>
            <option value="client">客户端 (client)</option>
            <option value="system">系统 (system)</option>
          </select>
          <input
            v-model="logFilters.action"
            type="text"
            class="input"
            style="width: 180px"
            placeholder="按 action 过滤"
            @keyup.enter="loadAuditLogs(1)"
          />
          <button type="button" class="btn btn-sm" @click="loadAuditLogs(1)">查询</button>
        </div>
      </div>

      <div v-if="logsError" class="alert alert-danger" style="margin-bottom: 12px">{{ logsError }}</div>
      <div v-if="logsLoading" class="empty-state">加载中...</div>
      <div v-else-if="logs.length === 0" class="empty-state">暂无数据</div>
      <div v-else class="table-wrap mobile-cards">
        <table class="data-table">
          <thead>
            <tr>
              <th>时间</th>
              <th>操作主体</th>
              <th>动作 (action)</th>
              <th>目标对象</th>
              <th>脱敏详情 (detail_json)</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="log in logs" :key="log.id">
              <td data-label="时间" class="tabular-nums">{{ formatDateTime(log.created_at) }}</td>
              <td data-label="操作主体">
                <span class="badge badge-neutral">{{ log.actor_type }}</span>
                <span class="mono" style="margin-left: 6px; color: var(--text-secondary)">
                  {{ log.actor_id.slice(0, 10) }}
                </span>
              </td>
              <td data-label="动作" class="mono">{{ log.action }}</td>
              <td data-label="目标对象" class="mono">{{ log.target_type }}:{{ log.target_id.slice(0, 10) }}</td>
              <td data-label="脱敏详情" class="mono" style="max-width: 380px; word-break: break-all; color: var(--text-secondary)">
                {{ log.detail_json }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="logsTotal > 0" class="pagination tabular-nums">
        <span>共 {{ logsTotal }} 条日志 · 第 {{ logsPage }} 页</span>
        <div class="toolbar">
          <button type="button" class="btn btn-sm" :disabled="logsPage <= 1" @click="loadAuditLogs(logsPage - 1)">
            上一页
          </button>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="logsPage * 20 >= logsTotal"
            @click="loadAuditLogs(logsPage + 1)"
          >
            下一页
          </button>
        </div>
      </div>
    </section>
  </div>
</template>
