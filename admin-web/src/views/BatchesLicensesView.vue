<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import { apiClient, ApiError } from '@/api/client';
import ConfirmModal from '@/components/ConfirmModal.vue';
import OneTimeCodesModal from '@/components/OneTimeCodesModal.vue';
import { useToastStore } from '@/stores/toast';
import type { Batch, LicenseStatus, LicenseType, MaskedLicense } from '@/types/api';
import {
  formatDateTime,
  LICENSE_STATUS_LABELS,
  LICENSE_TYPE_LABELS,
  licenseStatusBadgeClass,
  triggerBrowserDownload,
} from '@/utils/format';

const toast = useToastStore();

// Create batch & generate form
const createForm = reactive({
  name: '',
  note: '',
  license_type: 'month' as LicenseType,
  duration_days: 30,
  quantity: 10,
});
const creating = ref(false);

// One-time codes modal
const codesModalOpen = ref(false);
const generatedBatch = ref<Batch | null>(null);
const generatedCodes = ref<string[]>([]);

// Batches list
const batches = ref<Batch[]>([]);
const batchesLoading = ref(false);
const batchesError = ref('');

// Licenses list & filters
const licenses = ref<MaskedLicense[]>([]);
const licensesTotal = ref(0);
const licensesPage = ref(1);
const licensesPageSize = 20;
const licensesLoading = ref(false);
const licensesError = ref('');
const filters = reactive({
  status: '' as '' | LicenseStatus,
  batch_id: '',
  q: '',
});

// Action confirmation modal
type LicenseActionType = 'revoke' | 'disable' | 'enable' | 'extend' | 'rebind';
const actionModal = reactive<{
  open: boolean;
  type: LicenseActionType;
  target: MaskedLicense | null;
  loading: boolean;
}>({
  open: false,
  type: 'revoke',
  target: null,
  loading: false,
});

async function loadBatches(): Promise<void> {
  batchesLoading.value = true;
  batchesError.value = '';
  try {
    const res = await apiClient.getBatches({ page: 1, page_size: 50 });
    batches.value = res.items;
  } catch (err) {
    batchesError.value = err instanceof ApiError ? err.message : '加载批次列表失败。';
  } finally {
    batchesLoading.value = false;
  }
}

async function loadLicenses(page = licensesPage.value): Promise<void> {
  licensesLoading.value = true;
  licensesError.value = '';
  licensesPage.value = page;
  try {
    const res = await apiClient.getLicenses({
      status: filters.status || undefined,
      batch_id: filters.batch_id || undefined,
      q: filters.q.trim() || undefined,
      page,
      page_size: licensesPageSize,
    });
    licenses.value = res.items;
    licensesTotal.value = res.total;
  } catch (err) {
    licensesError.value = err instanceof ApiError ? err.message : '加载授权列表失败。';
  } finally {
    licensesLoading.value = false;
  }
}

async function handleCreateAndGenerate(): Promise<void> {
  if (!createForm.name.trim()) {
    toast.warning('请输入批次名称');
    return;
  }
  if (createForm.license_type === 'custom' && (!createForm.duration_days || createForm.duration_days < 1)) {
    toast.warning('自定义期限必须填写大于 0 的有效天数');
    return;
  }
  if (createForm.quantity < 1 || createForm.quantity > 500) {
    toast.warning('单次生成数量必须在 1 至 500 之间');
    return;
  }

  creating.value = true;
  try {
    const res = await apiClient.generateLicenses({
      name: createForm.name.trim(),
      note: createForm.note.trim(),
      license_type: createForm.license_type,
      duration_days: createForm.license_type === 'custom' ? createForm.duration_days : null,
      quantity: createForm.quantity,
    });
    generatedBatch.value = res.batch;
    generatedCodes.value = res.codes;
    codesModalOpen.value = true;
    createForm.name = '';
    createForm.note = '';
    toast.success(`已生成 ${res.codes.length} 枚激活码`);
    await Promise.all([loadBatches(), loadLicenses(1)]);
  } catch (err) {
    toast.danger(err instanceof ApiError ? err.message : '生成激活码失败');
  } finally {
    creating.value = false;
  }
}

function openActionModal(type: LicenseActionType, license: MaskedLicense): void {
  actionModal.type = type;
  actionModal.target = license;
  actionModal.open = true;
}

function modalPropsForAction() {
  const code = actionModal.target?.code_masked || actionModal.target?.code_prefix || '';
  switch (actionModal.type) {
    case 'revoke':
      return {
        title: `撤销授权 (${code})`,
        description: '撤销后该授权永久失效，绑定设备将在下次心跳时立即停机，此操作不可逆。',
        confirmLabel: '确认撤销',
        tone: 'danger' as const,
        requireDoubleConfirm: true,
        showReasonInput: true,
        showNumberInput: false,
      };
    case 'disable':
      return {
        title: `禁用授权 (${code})`,
        description: '禁用后绑定设备将在下次心跳立即停机，后续可通过“启用”恢复。',
        confirmLabel: '确认禁用',
        tone: 'warning' as const,
        requireDoubleConfirm: true,
        showReasonInput: true,
        showNumberInput: false,
      };
    case 'enable':
      return {
        title: `启用授权 (${code})`,
        description: '重新启用已禁用的授权（若原已绑定设备则恢复为已激活，否则恢复为未使用）。',
        confirmLabel: '确认启用',
        tone: 'primary' as const,
        requireDoubleConfirm: false,
        showReasonInput: true,
        showNumberInput: false,
      };
    case 'extend':
      return {
        title: `延期授权 (${code})`,
        description: '为当前授权增加有效天数，并递增 license_version。',
        confirmLabel: '确认延期',
        tone: 'primary' as const,
        requireDoubleConfirm: false,
        showReasonInput: true,
        showNumberInput: true,
      };
    case 'rebind':
      return {
        title: `受控换绑 (${code})`,
        description: '将清空 bound_device_id 并保留原到期时间，原设备下次心跳将立即失效并收到 DEVICE_REBOUND。',
        confirmLabel: '确认换绑',
        tone: 'warning' as const,
        requireDoubleConfirm: true,
        showReasonInput: true,
        showNumberInput: false,
      };
  }
}

async function handleConfirmAction(payload: { reason: string; numberValue: number }): Promise<void> {
  if (!actionModal.target) return;
  actionModal.loading = true;
  const id = actionModal.target.id;
  try {
    if (actionModal.type === 'revoke') {
      await apiClient.revokeLicense(id, payload.reason);
      toast.success('授权已撤销');
    } else if (actionModal.type === 'disable') {
      await apiClient.disableLicense(id, payload.reason);
      toast.success('授权已禁用');
    } else if (actionModal.type === 'enable') {
      await apiClient.enableLicense(id, payload.reason);
      toast.success('授权已重新启用');
    } else if (actionModal.type === 'extend') {
      await apiClient.extendLicense(id, payload.numberValue, payload.reason);
      toast.success(`已延期 ${payload.numberValue} 天`);
    } else if (actionModal.type === 'rebind') {
      await apiClient.rebindLicense(id, payload.reason);
      toast.success('已完成受控换绑释放');
    }
    actionModal.open = false;
    await loadLicenses();
  } catch (err) {
    toast.danger(err instanceof ApiError ? err.message : '操作执行失败');
  } finally {
    actionModal.loading = false;
  }
}

async function handleExportCsv(): Promise<void> {
  try {
    const { text, filename } = await apiClient.exportLicensesCsv({
      status: filters.status || undefined,
      batch_id: filters.batch_id || undefined,
    });
    triggerBrowserDownload(filename, text, 'text/csv;charset=utf-8');
    toast.success('脱敏 CSV 导出成功');
  } catch (err) {
    toast.danger(err instanceof ApiError ? err.message : '导出 CSV 失败');
  }
}

const licensesSectionRef = ref<HTMLElement | null>(null);

async function viewBatchLicenses(batchId: string): Promise<void> {
  filters.batch_id = batchId;
  await loadLicenses(1);
  licensesSectionRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

onMounted(async () => {
  await Promise.all([loadBatches(), loadLicenses(1)]);
});
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1 class="page-title">批次与激活码管理</h1>
        <p class="page-subtitle">服务端仅存储激活码 HMAC 摘要，新建明文激活码仅展示一次；列表与导出均为脱敏格式</p>
      </div>
      <div class="toolbar">
        <button type="button" class="btn" @click="handleExportCsv" data-testid="export-csv-btn">
          导出脱敏 CSV
        </button>
      </div>
    </div>

    <!-- Create Batch & Generate Codes -->
    <section class="card" style="margin-bottom: 18px">
      <div class="card-header">
        <h2 class="card-title">新建批次并签发激活码</h2>
      </div>
      <form @submit.prevent="handleCreateAndGenerate" data-testid="create-batch-form">
        <div class="form-grid">
          <div class="form-field">
            <label class="form-label">批次名称 *</label>
            <input
              v-model="createForm.name"
              type="text"
              class="input"
              placeholder="例如：2026-12 渠道月卡"
              data-testid="batch-name-input"
            />
          </div>
          <div class="form-field">
            <label class="form-label">授权类型</label>
            <select v-model="createForm.license_type" class="select" data-testid="batch-type-select">
              <option v-for="(label, key) in LICENSE_TYPE_LABELS" :key="key" :value="key">
                {{ label }}
              </option>
            </select>
          </div>
          <div v-if="createForm.license_type === 'custom'" class="form-field">
            <label class="form-label">自定义有效天数 *</label>
            <input
              v-model.number="createForm.duration_days"
              type="number"
              min="1"
              class="input tabular-nums"
              data-testid="batch-custom-days"
            />
          </div>
          <div class="form-field">
            <label class="form-label">生成数量 (1–500)</label>
            <input
              v-model.number="createForm.quantity"
              type="number"
              min="1"
              max="500"
              class="input tabular-nums"
              data-testid="batch-quantity-input"
            />
          </div>
          <div class="form-field">
            <label class="form-label">批次备注</label>
            <input
              v-model="createForm.note"
              type="text"
              class="input"
              placeholder="可选：渠道或用途说明"
              data-testid="batch-note-input"
            />
          </div>
        </div>
        <div class="form-actions-mobile-full" style="margin-top: 14px; display: flex; justify-content: flex-end">
          <button type="submit" class="btn btn-primary" :disabled="creating" data-testid="generate-codes-btn">
            {{ creating ? '签发中...' : '创建批次并生成激活码' }}
          </button>
        </div>
      </form>
    </section>

    <!-- Batches overview table -->
    <section class="card" style="margin-bottom: 18px">
      <div class="card-header">
        <h2 class="card-title">批次记录</h2>
        <button type="button" class="btn btn-sm" @click="loadBatches">刷新</button>
      </div>
      <div v-if="batchesError" class="alert alert-danger" style="margin-bottom: 12px">{{ batchesError }}</div>
      <div v-if="batchesLoading" class="empty-state">加载中...</div>
      <div v-else-if="batches.length === 0" class="empty-state" data-testid="batches-empty">暂无数据</div>
      <div v-else class="table-wrap mobile-cards">
        <table class="data-table">
          <thead>
            <tr>
              <th>批次名称</th>
              <th>授权类型</th>
              <th>数量</th>
              <th>备注</th>
              <th>创建时间</th>
              <th>筛选</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="b in batches" :key="b.id">
              <td data-label="批次名称">{{ b.name }}</td>
              <td data-label="授权类型">{{ LICENSE_TYPE_LABELS[b.license_type] || b.license_type }}</td>
              <td data-label="数量" class="tabular-nums">{{ b.quantity }}</td>
              <td data-label="备注" style="color: var(--text-secondary)">{{ b.note || '—' }}</td>
              <td data-label="创建时间" class="tabular-nums">{{ formatDateTime(b.created_at) }}</td>
              <td data-label="筛选" class="cell-actions">
                <button
                  type="button"
                  class="btn btn-sm"
                  @click="viewBatchLicenses(b.id)"
                >
                  查看激活码
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- Masked Licenses list -->
    <section ref="licensesSectionRef" id="licenses-section" class="card">
      <div class="card-header">
        <h2 class="card-title">授权与激活码列表（脱敏）</h2>
        <div class="toolbar">
          <select v-model="filters.status" class="select" style="width: 130px" @change="loadLicenses(1)">
            <option value="">全部状态</option>
            <option v-for="(label, key) in LICENSE_STATUS_LABELS" :key="key" :value="key">
              {{ label }}
            </option>
          </select>
          <select v-model="filters.batch_id" class="select" style="width: 170px" @change="loadLicenses(1)">
            <option value="">全部批次</option>
            <option v-for="b in batches" :key="b.id" :value="b.id">{{ b.name }}</option>
          </select>
          <input
            v-model="filters.q"
            type="text"
            class="input"
            style="width: 180px"
            placeholder="前缀/设备 ID 搜索"
            @keyup.enter="loadLicenses(1)"
          />
          <button type="button" class="btn" @click="loadLicenses(1)">查询</button>
        </div>
      </div>

      <div v-if="licensesError" class="alert alert-danger" style="margin-bottom: 12px">{{ licensesError }}</div>
      <div v-if="licensesLoading" class="empty-state">加载中...</div>
      <div v-else-if="licenses.length === 0" class="empty-state" data-testid="licenses-empty">暂无数据</div>
      <div v-else class="table-wrap mobile-cards">
        <table class="data-table">
          <thead>
            <tr>
              <th>脱敏激活码</th>
              <th>类型</th>
              <th>状态</th>
              <th>绑定设备</th>
              <th>到期时间</th>
              <th>版本 / 换绑</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="lic in licenses" :key="lic.id">
              <td data-label="激活码" class="mono">{{ lic.code_masked || `${lic.code_prefix}**-****-****` }}</td>
              <td data-label="类型">{{ LICENSE_TYPE_LABELS[lic.license_type] || lic.license_type }}</td>
              <td data-label="状态">
                <span :class="licenseStatusBadgeClass(lic.status)">
                  {{ LICENSE_STATUS_LABELS[lic.status] || lic.status }}
                </span>
              </td>
              <td data-label="绑定设备" class="mono" style="color: var(--text-secondary)">
                {{ lic.bound_device_id ? `${lic.bound_device_id.slice(0, 8)}...` : '未绑定' }}
              </td>
              <td data-label="到期时间" class="tabular-nums">
                {{ lic.license_type === 'permanent' ? '永久有效' : formatDateTime(lic.expires_at) }}
              </td>
              <td data-label="版本 / 换绑" class="tabular-nums">v{{ lic.license_version }} / {{ lic.rebind_count }} 次</td>
              <td data-label="操作" class="cell-actions">
                <div class="toolbar" style="gap: 6px">
                  <button
                    v-if="lic.status !== 'revoked' && lic.license_type !== 'permanent'"
                    type="button"
                    class="btn btn-sm"
                    @click="openActionModal('extend', lic)"
                    :data-testid="`extend-btn-${lic.id}`"
                  >
                    延期
                  </button>
                  <button
                    v-if="lic.status === 'active' && lic.bound_device_id"
                    type="button"
                    class="btn btn-sm btn-warning"
                    @click="openActionModal('rebind', lic)"
                    :data-testid="`rebind-btn-${lic.id}`"
                  >
                    换绑
                  </button>
                  <button
                    v-if="lic.status === 'active' || lic.status === 'unused'"
                    type="button"
                    class="btn btn-sm btn-warning"
                    @click="openActionModal('disable', lic)"
                    :data-testid="`disable-btn-${lic.id}`"
                  >
                    禁用
                  </button>
                  <button
                    v-if="lic.status === 'disabled'"
                    type="button"
                    class="btn btn-sm"
                    @click="openActionModal('enable', lic)"
                    :data-testid="`enable-btn-${lic.id}`"
                  >
                    启用
                  </button>
                  <button
                    v-if="lic.status !== 'revoked'"
                    type="button"
                    class="btn btn-sm btn-danger"
                    @click="openActionModal('revoke', lic)"
                    :data-testid="`revoke-btn-${lic.id}`"
                  >
                    撤销
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="licensesTotal > 0" class="pagination tabular-nums">
        <span>共 {{ licensesTotal }} 条记录 · 第 {{ licensesPage }} 页</span>
        <div class="toolbar">
          <button
            type="button"
            class="btn btn-sm"
            :disabled="licensesPage <= 1"
            @click="loadLicenses(licensesPage - 1)"
          >
            上一页
          </button>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="licensesPage * licensesPageSize >= licensesTotal"
            @click="loadLicenses(licensesPage + 1)"
          >
            下一页
          </button>
        </div>
      </div>
    </section>

    <OneTimeCodesModal
      :open="codesModalOpen"
      :batch="generatedBatch"
      :codes="generatedCodes"
      @close="codesModalOpen = false"
    />

    <ConfirmModal
      :open="actionModal.open"
      v-bind="modalPropsForAction()"
      :loading="actionModal.loading"
      @cancel="actionModal.open = false"
      @confirm="handleConfirmAction"
    />
  </div>
</template>
