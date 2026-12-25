<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import { apiClient, ApiError } from '@/api/client';
import ConfirmModal from '@/components/ConfirmModal.vue';
import { useToastStore } from '@/stores/toast';
import type { TermsStatus, TermsVersion } from '@/types/api';
import { formatDateTime, TERMS_STATUS_LABELS, termsStatusBadgeClass } from '@/utils/format';

const toast = useToastStore();

const termsList = ref<TermsVersion[]>([]);
const loading = ref(false);
const error = ref('');
const statusFilter = ref<'' | TermsStatus>('');

const form = reactive({
  version: '',
  version_code: 1,
  title: '《TankPilot 用户服务协议与全面免责声明》',
  effective_at: new Date().toISOString().slice(0, 19) + 'Z',
  content_text: '',
});
const creating = ref(false);

const previewTarget = ref<TermsVersion | null>(null);

const publishModal = reactive<{
  open: boolean;
  target: TermsVersion | null;
  loading: boolean;
}>({
  open: false,
  target: null,
  loading: false,
});

async function loadTerms(): Promise<void> {
  loading.value = true;
  error.value = '';
  try {
    const res = await apiClient.getTerms({
      status: statusFilter.value || undefined,
      page: 1,
      page_size: 50,
    });
    termsList.value = res.items;
  } catch (err) {
    error.value = err instanceof ApiError ? err.message : '加载条款列表失败。';
  } finally {
    loading.value = false;
  }
}

async function handleCreateDraft(): Promise<void> {
  if (!form.version.trim() || !form.title.trim() || !form.content_text.trim() || !form.effective_at.trim()) {
    toast.warning('请完整填写版本号、标题、生效时间与条款纯文本正文');
    return;
  }
  creating.value = true;
  try {
    await apiClient.createTerms({
      version: form.version.trim(),
      version_code: form.version_code,
      title: form.title.trim(),
      content_text: form.content_text,
      effective_at: form.effective_at.trim(),
    });
    toast.success('条款草稿已保存');
    form.version = '';
    form.content_text = '';
    await loadTerms();
  } catch (err) {
    toast.danger(err instanceof ApiError ? err.message : '创建条款草稿失败');
  } finally {
    creating.value = false;
  }
}

function openPublishModal(item: TermsVersion): void {
  publishModal.target = item;
  publishModal.open = true;
}

async function handlePublishTerms(): Promise<void> {
  if (!publishModal.target) return;
  publishModal.loading = true;
  try {
    await apiClient.publishTerms(publishModal.target.id);
    toast.success(`条款 v${publishModal.target.version} 已由服务端签名发布，旧版本已自动归档`);
    publishModal.open = false;
    await loadTerms();
  } catch (err) {
    toast.danger(err instanceof ApiError ? err.message : '发布条款失败');
  } finally {
    publishModal.loading = false;
  }
}

onMounted(loadTerms);
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1 class="page-title">用户条款管理</h1>
        <p class="page-subtitle">支持纯文本条款草稿编辑、历史归档追溯及服务端 Terms Ed25519 私钥签名发布</p>
      </div>
    </div>

    <section class="card" style="margin-bottom: 18px">
      <div class="card-header">
        <h2 class="card-title">起草新条款版本</h2>
      </div>
      <form @submit.prevent="handleCreateDraft" data-testid="create-terms-form">
        <div class="form-grid">
          <div class="form-field">
            <label class="form-label">版本号 (version) *</label>
            <input v-model="form.version" type="text" class="input" placeholder="1.0.0" />
          </div>
          <div class="form-field">
            <label class="form-label">递增版本码 (version_code) *</label>
            <input v-model.number="form.version_code" type="number" min="1" class="input tabular-nums" />
          </div>
          <div class="form-field">
            <label class="form-label">条款标题 *</label>
            <input v-model="form.title" type="text" class="input" />
          </div>
          <div class="form-field">
            <label class="form-label">生效时间 (UTC ISO-8601) *</label>
            <input v-model="form.effective_at" type="text" class="input mono" />
          </div>
        </div>

        <div class="form-field" style="margin-top: 12px">
          <label class="form-label">条款纯文本正文（禁止 HTML/JS） *</label>
          <textarea
            v-model="form.content_text"
            class="textarea"
            rows="6"
            placeholder="请输入完整的用户服务协议与免责声明纯文本..."
          />
        </div>

        <div class="form-actions-mobile-full" style="margin-top: 14px; display: flex; justify-content: flex-end">
          <button type="submit" class="btn btn-primary" :disabled="creating">
            {{ creating ? '保存中...' : '保存条款草稿' }}
          </button>
        </div>
      </form>
    </section>

    <section class="card">
      <div class="card-header">
        <h2 class="card-title">条款版本历史</h2>
        <div class="toolbar">
          <select v-model="statusFilter" class="select" style="width: 140px" @change="loadTerms">
            <option value="">全部状态</option>
            <option v-for="(label, key) in TERMS_STATUS_LABELS" :key="key" :value="key">
              {{ label }}
            </option>
          </select>
          <button type="button" class="btn btn-sm" @click="loadTerms">刷新</button>
        </div>
      </div>

      <div v-if="error" class="alert alert-danger" style="margin-bottom: 12px">{{ error }}</div>
      <div v-if="loading" class="empty-state">加载中...</div>
      <div v-else-if="termsList.length === 0" class="empty-state">暂无数据</div>
      <div v-else class="table-wrap mobile-cards">
        <table class="data-table">
          <thead>
            <tr>
              <th>版本</th>
              <th>版本码</th>
              <th>标题</th>
              <th>状态</th>
              <th>生效时间</th>
              <th>发布时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in termsList" :key="item.id">
              <td data-label="版本" class="mono">v{{ item.version }}</td>
              <td data-label="版本码" class="tabular-nums">{{ item.version_code }}</td>
              <td data-label="标题">{{ item.title }}</td>
              <td data-label="状态">
                <span :class="termsStatusBadgeClass(item.status)">
                  {{ TERMS_STATUS_LABELS[item.status] || item.status }}
                </span>
              </td>
              <td data-label="生效时间" class="tabular-nums">{{ formatDateTime(item.effective_at) }}</td>
              <td data-label="发布时间" class="tabular-nums">{{ formatDateTime(item.published_at) }}</td>
              <td data-label="操作" class="cell-actions">
                <div class="toolbar" style="gap: 6px">
                  <button type="button" class="btn btn-sm" @click="previewTarget = item">预览正文</button>
                  <button
                    v-if="item.status === 'draft'"
                    type="button"
                    class="btn btn-sm btn-warning"
                    @click="openPublishModal(item)"
                    :data-testid="`publish-terms-btn-${item.id}`"
                  >
                    签名并发布
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- Preview modal -->
    <div v-if="previewTarget" class="modal-backdrop" role="dialog" aria-modal="true">
      <div class="modal-panel modal-panel-lg">
        <h3 class="modal-title">{{ previewTarget.title }} (v{{ previewTarget.version }})</h3>
        <div style="font-size: 12px; color: var(--text-muted); margin-bottom: 10px" class="mono">
          SHA-256: {{ previewTarget.content_sha256 }}
        </div>
        <textarea class="textarea" readonly rows="12" :value="previewTarget.content_text" />
        <div class="modal-actions">
          <button type="button" class="btn btn-primary" @click="previewTarget = null">关闭预览</button>
        </div>
      </div>
    </div>

    <ConfirmModal
      :open="publishModal.open"
      :title="`签名并发布条款 (v${publishModal.target?.version || ''})`"
      description="服务端将使用 Terms Ed25519 私钥对该条款签发签名，并将先前已发布的条款原子归档。"
      confirm-label="确认签名并发布"
      tone="warning"
      :require-double-confirm="true"
      :loading="publishModal.loading"
      @cancel="publishModal.open = false"
      @confirm="handlePublishTerms"
    />
  </div>
</template>
