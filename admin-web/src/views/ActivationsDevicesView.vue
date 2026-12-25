<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import { apiClient, ApiError } from '@/api/client';
import ConfirmModal from '@/components/ConfirmModal.vue';
import { useToastStore } from '@/stores/toast';
import type { ActivationAction, ActivationRecord, DeviceRecord } from '@/types/api';
import { ACTIVATION_ACTION_LABELS, formatDateTime } from '@/utils/format';

const toast = useToastStore();

// Activations
const activations = ref<ActivationRecord[]>([]);
const activationsTotal = ref(0);
const activationsPage = ref(1);
const activationsLoading = ref(false);
const activationsError = ref('');
const actionFilter = ref<'' | ActivationAction>('');

// Devices
const devices = ref<DeviceRecord[]>([]);
const devicesTotal = ref(0);
const devicesPage = ref(1);
const devicesLoading = ref(false);
const devicesError = ref('');
const deviceStatusFilter = ref<'' | 'active' | 'revoked'>('');

// Revoke device modal
const revokeModal = reactive<{
  open: boolean;
  target: DeviceRecord | null;
  loading: boolean;
}>({
  open: false,
  target: null,
  loading: false,
});

async function loadActivations(page = activationsPage.value): Promise<void> {
  activationsLoading.value = true;
  activationsError.value = '';
  activationsPage.value = page;
  try {
    const res = await apiClient.getActivations({
      action: actionFilter.value || undefined,
      page,
      page_size: 20,
    });
    activations.value = res.items;
    activationsTotal.value = res.total;
  } catch (err) {
    activationsError.value = err instanceof ApiError ? err.message : '加载激活记录失败。';
  } finally {
    activationsLoading.value = false;
  }
}

async function loadDevices(page = devicesPage.value): Promise<void> {
  devicesLoading.value = true;
  devicesError.value = '';
  devicesPage.value = page;
  try {
    const res = await apiClient.getDevices({
      status: deviceStatusFilter.value || undefined,
      page,
      page_size: 20,
    });
    devices.value = res.items;
    devicesTotal.value = res.total;
  } catch (err) {
    devicesError.value = err instanceof ApiError ? err.message : '加载设备列表失败。';
  } finally {
    devicesLoading.value = false;
  }
}

function openRevokeDevice(device: DeviceRecord): void {
  revokeModal.target = device;
  revokeModal.open = true;
}

async function handleRevokeDevice(payload: { reason: string }): Promise<void> {
  if (!revokeModal.target) return;
  revokeModal.loading = true;
  try {
    await apiClient.revokeDevice(revokeModal.target.id, payload.reason);
    toast.success('设备已撤销');
    revokeModal.open = false;
    await Promise.all([loadDevices(), loadActivations()]);
  } catch (err) {
    toast.danger(err instanceof ApiError ? err.message : '撤销设备失败');
  } finally {
    revokeModal.loading = false;
  }
}

onMounted(async () => {
  await Promise.all([loadActivations(1), loadDevices(1)]);
});
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1 class="page-title">激活时间线与设备管理</h1>
        <p class="page-subtitle">查看全量激活/恢复/换绑事件与设备持有状态（仅展示非敏感设备摘要）</p>
      </div>
    </div>

    <!-- Activation Timeline -->
    <section class="card" style="margin-bottom: 18px">
      <div class="card-header">
        <h2 class="card-title">激活与状态变更时间线</h2>
        <div class="toolbar">
          <select v-model="actionFilter" class="select" style="width: 170px" @change="loadActivations(1)">
            <option value="">全部事件类型</option>
            <option v-for="(label, key) in ACTIVATION_ACTION_LABELS" :key="key" :value="key">
              {{ label }}
            </option>
          </select>
          <button type="button" class="btn btn-sm" @click="loadActivations(1)">刷新</button>
        </div>
      </div>

      <div v-if="activationsError" class="alert alert-danger" style="margin-bottom: 12px">{{ activationsError }}</div>
      <div v-if="activationsLoading" class="empty-state">加载中...</div>
      <div v-else-if="activations.length === 0" class="empty-state">暂无数据</div>
      <div v-else class="table-wrap mobile-cards">
        <table class="data-table">
          <thead>
            <tr>
              <th>时间</th>
              <th>动作类型</th>
              <th>授权 ID</th>
              <th>设备 ID</th>
              <th>客户端版本</th>
              <th>IP 摘要</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="act in activations" :key="act.id">
              <td data-label="时间" class="tabular-nums">{{ formatDateTime(act.created_at) }}</td>
              <td data-label="动作类型">
                <span class="badge badge-accent">
                  {{ ACTIVATION_ACTION_LABELS[act.action] || act.action }}
                </span>
              </td>
              <td data-label="授权 ID" class="mono">{{ act.license_id.slice(0, 12) }}...</td>
              <td data-label="设备 ID" class="mono">{{ act.device_id.slice(0, 12) }}...</td>
              <td data-label="客户端版本" class="tabular-nums">{{ act.app_version || '—' }}</td>
              <td data-label="IP 摘要" class="mono" style="color: var(--text-muted)">{{ act.ip_hash.slice(0, 12) }}...</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="activationsTotal > 0" class="pagination tabular-nums">
        <span>共 {{ activationsTotal }} 条记录 · 第 {{ activationsPage }} 页</span>
        <div class="toolbar">
          <button
            type="button"
            class="btn btn-sm"
            :disabled="activationsPage <= 1"
            @click="loadActivations(activationsPage - 1)"
          >
            上一页
          </button>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="activationsPage * 20 >= activationsTotal"
            @click="loadActivations(activationsPage + 1)"
          >
            下一页
          </button>
        </div>
      </div>
    </section>

    <!-- Devices Table -->
    <section class="card">
      <div class="card-header">
        <h2 class="card-title">绑定设备列表</h2>
        <div class="toolbar">
          <select v-model="deviceStatusFilter" class="select" style="width: 140px" @change="loadDevices(1)">
            <option value="">全部状态</option>
            <option value="active">正常 (active)</option>
            <option value="revoked">已撤销 (revoked)</option>
          </select>
          <button type="button" class="btn btn-sm" @click="loadDevices(1)">刷新</button>
        </div>
      </div>

      <div v-if="devicesError" class="alert alert-danger" style="margin-bottom: 12px">{{ devicesError }}</div>
      <div v-if="devicesLoading" class="empty-state">加载中...</div>
      <div v-else-if="devices.length === 0" class="empty-state">暂无数据</div>
      <div v-else class="table-wrap mobile-cards">
        <table class="data-table">
          <thead>
            <tr>
              <th>设备标签</th>
              <th>设备 ID</th>
              <th>状态</th>
              <th>首次上线</th>
              <th>最近活跃</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="dev in devices" :key="dev.id">
              <td data-label="设备标签">{{ dev.device_label || '未标注设备' }}</td>
              <td data-label="设备 ID" class="mono">{{ dev.id.slice(0, 12) }}...</td>
              <td data-label="状态">
                <span :class="dev.status === 'active' ? 'badge badge-success' : 'badge badge-danger'">
                  {{ dev.status === 'active' ? '正常' : '已撤销' }}
                </span>
              </td>
              <td data-label="首次上线" class="tabular-nums">{{ formatDateTime(dev.first_seen_at) }}</td>
              <td data-label="最近活跃" class="tabular-nums">{{ formatDateTime(dev.last_seen_at) }}</td>
              <td data-label="操作" class="cell-actions">
                <button
                  v-if="dev.status === 'active'"
                  type="button"
                  class="btn btn-sm btn-danger"
                  @click="openRevokeDevice(dev)"
                  :data-testid="`revoke-device-btn-${dev.id}`"
                >
                  撤销设备
                </button>
                <span v-else style="color: var(--text-muted); font-size: 12px">已停用</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="devicesTotal > 0" class="pagination tabular-nums">
        <span>共 {{ devicesTotal }} 台设备 · 第 {{ devicesPage }} 页</span>
        <div class="toolbar">
          <button
            type="button"
            class="btn btn-sm"
            :disabled="devicesPage <= 1"
            @click="loadDevices(devicesPage - 1)"
          >
            上一页
          </button>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="devicesPage * 20 >= devicesTotal"
            @click="loadDevices(devicesPage + 1)"
          >
            下一页
          </button>
        </div>
      </div>
    </section>

    <ConfirmModal
      :open="revokeModal.open"
      :title="`撤销设备 (${revokeModal.target?.device_label || revokeModal.target?.id || ''})`"
      description="撤销该设备后，该设备持有证明 (PoP) 请求将被服务端立即拒绝，并导致关联会话停机。"
      confirm-label="确认撤销设备"
      tone="danger"
      :require-double-confirm="true"
      :show-reason-input="true"
      :loading="revokeModal.loading"
      @cancel="revokeModal.open = false"
      @confirm="handleRevokeDevice"
    />
  </div>
</template>
