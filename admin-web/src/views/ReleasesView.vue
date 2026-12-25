<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import { apiClient, ApiError } from '@/api/client';
import ConfirmModal from '@/components/ConfirmModal.vue';
import { useToastStore } from '@/stores/toast';
import type { AppRelease, ReleaseChannel } from '@/types/api';
import { formatBytes, formatDateTime } from '@/utils/format';

const toast = useToastStore();

const releases = ref<AppRelease[]>([]);
const loading = ref(false);
const error = ref('');
const channelFilter = ref<'' | ReleaseChannel>('');

const form = reactive({
  version: '',
  version_code: 100,
  channel: 'stable' as ReleaseChannel,
  download_url: '',
  sha256: '',
  size_bytes: 0,
  min_supported_version_code: 100,
  changelog_md: '',
  manifest_payload_json: '',
  manifest_signature_b64: '',
});
const submitting = ref(false);

const publishModal = reactive<{
  open: boolean;
  target: AppRelease | null;
  loading: boolean;
}>({
  open: false,
  target: null,
  loading: false,
});

function syncFieldsFromManifestJson(): void {
  const raw = form.manifest_payload_json.trim();
  if (!raw) return;
  try {
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const payload = (parsed.payload && typeof parsed.payload === 'object' ? parsed.payload : parsed) as Record<
      string,
      unknown
    >;
    if (typeof payload.version === 'string') form.version = payload.version;
    if (typeof payload.version_code === 'number') form.version_code = payload.version_code;
    if (payload.channel === 'stable' || payload.channel === 'beta') form.channel = payload.channel;
    if (typeof payload.download_url === 'string') form.download_url = payload.download_url;
    if (typeof payload.sha256 === 'string') form.sha256 = payload.sha256;
    if (typeof payload.size_bytes === 'number') form.size_bytes = payload.size_bytes;
    if (typeof payload.min_supported_version_code === 'number') {
      form.min_supported_version_code = payload.min_supported_version_code;
    }
    if (typeof payload.changelog_md === 'string') form.changelog_md = payload.changelog_md;
    if (typeof parsed.signature_b64 === 'string' && !form.manifest_signature_b64.trim()) {
      form.manifest_signature_b64 = parsed.signature_b64;
    }
    if (parsed.payload && typeof parsed.payload === 'object') {
      form.manifest_payload_json = JSON.stringify(parsed.payload);
    }
    toast.info('已从 manifest_payload_json 自动解析版本字段');
  } catch {
    toast.warning('JSON 解析失败，请检查 manifest_payload_json 格式');
  }
}

async function loadReleases(): Promise<void> {
  loading.value = true;
  error.value = '';
  try {
    const res = await apiClient.getReleases({
      channel: channelFilter.value || undefined,
      page: 1,
      page_size: 50,
    });
    releases.value = res.items;
  } catch (err) {
    error.value = err instanceof ApiError ? err.message : '加载版本列表失败。';
  } finally {
    loading.value = false;
  }
}

async function handleCreateRelease(): Promise<void> {
  if (
    !form.version.trim() ||
    !form.download_url.trim() ||
    !form.sha256.trim() ||
    !form.manifest_payload_json.trim() ||
    !form.manifest_signature_b64.trim()
  ) {
    toast.warning('请完整填写版本号、下载地址、SHA-256、离线规范 JSON 载荷与 Ed25519 签名');
    return;
  }
  submitting.value = true;
  try {
    await apiClient.createRelease({
      version: form.version.trim(),
      version_code: form.version_code,
      channel: form.channel,
      download_url: form.download_url.trim(),
      sha256: form.sha256.trim(),
      size_bytes: form.size_bytes,
      min_supported_version_code: form.min_supported_version_code,
      changelog_md: form.changelog_md,
      manifest_payload_json: form.manifest_payload_json.trim(),
      manifest_signature_b64: form.manifest_signature_b64.trim(),
    });
    toast.success('已创建版本草稿，发布前请二次确认');
    form.version = '';
    form.download_url = '';
    form.sha256 = '';
    form.size_bytes = 0;
    form.changelog_md = '';
    form.manifest_payload_json = '';
    form.manifest_signature_b64 = '';
    await loadReleases();
  } catch (err) {
    toast.danger(err instanceof ApiError ? err.message : '创建更新版本失败');
  } finally {
    submitting.value = false;
  }
}

function openPublishModal(release: AppRelease): void {
  publishModal.target = release;
  publishModal.open = true;
}

async function handlePublishRelease(): Promise<void> {
  if (!publishModal.target) return;
  publishModal.loading = true;
  try {
    await apiClient.publishRelease(publishModal.target.id);
    toast.success(`版本 ${publishModal.target.version} 已发布`);
    publishModal.open = false;
    await loadReleases();
  } catch (err) {
    toast.danger(err instanceof ApiError ? err.message : '发布版本失败');
  } finally {
    publishModal.loading = false;
  }
}

onMounted(loadReleases);
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1 class="page-title">版本更新管理</h1>
        <p class="page-subtitle">严格保存离线 Update Ed25519 私钥签名的不可变 manifest_payload_json，发布时绝不改写或重签</p>
      </div>
    </div>

    <section class="card" style="margin-bottom: 18px">
      <div class="card-header">
        <h2 class="card-title">录入新版本（离线签名清单）</h2>
        <button type="button" class="btn btn-sm" @click="syncFieldsFromManifestJson">
          从载荷 JSON 自动填充字段
        </button>
      </div>

      <form @submit.prevent="handleCreateRelease" data-testid="create-release-form">
        <div class="form-grid">
          <div class="form-field">
            <label class="form-label">版本号 (version) *</label>
            <input v-model="form.version" type="text" class="input" placeholder="0.1.0-alpha.1" />
          </div>
          <div class="form-field">
            <label class="form-label">递增版本码 (version_code) *</label>
            <input v-model.number="form.version_code" type="number" min="1" class="input tabular-nums" />
          </div>
          <div class="form-field">
            <label class="form-label">渠道 (channel)</label>
            <select v-model="form.channel" class="select">
              <option value="stable">stable（稳定版）</option>
              <option value="beta">beta（测试版）</option>
            </select>
          </div>
          <div class="form-field">
            <label class="form-label">最低支持版本码</label>
            <input
              v-model.number="form.min_supported_version_code"
              type="number"
              min="1"
              class="input tabular-nums"
            />
          </div>
          <div class="form-field">
            <label class="form-label">下载链接 (HTTPS URL) *</label>
            <input v-model="form.download_url" type="url" class="input mono" placeholder="https://..." />
          </div>
          <div class="form-field">
            <label class="form-label">安装包 SHA-256 (64位Hex) *</label>
            <input v-model="form.sha256" type="text" class="input mono" placeholder="64 位小写十六进制" />
          </div>
          <div class="form-field">
            <label class="form-label">文件字节数 (size_bytes) *</label>
            <input v-model.number="form.size_bytes" type="number" min="1" class="input tabular-nums" />
          </div>
        </div>

        <div class="form-field" style="margin-top: 12px">
          <label class="form-label">更新日志 (Markdown)</label>
          <textarea v-model="form.changelog_md" class="textarea" rows="3" placeholder="- 修复..." />
        </div>

        <div class="form-field" style="margin-top: 12px">
          <label class="form-label">离线签名规范 JSON 载荷 (manifest_payload_json) *</label>
          <textarea
            v-model="form.manifest_payload_json"
            class="textarea mono"
            rows="4"
            placeholder='{"channel":"stable","changelog_md":...}'
          />
        </div>

        <div class="form-field" style="margin-top: 12px">
          <label class="form-label">Ed25519 离线签名 (manifest_signature_b64，Base64url 无填充) *</label>
          <input v-model="form.manifest_signature_b64" type="text" class="input mono" />
        </div>

        <div class="form-actions-mobile-full" style="margin-top: 14px; display: flex; justify-content: flex-end">
          <button type="submit" class="btn btn-primary" :disabled="submitting">
            {{ submitting ? '保存中...' : '保存为待发布版本' }}
          </button>
        </div>
      </form>
    </section>

    <section class="card">
      <div class="card-header">
        <h2 class="card-title">版本列表</h2>
        <div class="toolbar">
          <select v-model="channelFilter" class="select" style="width: 140px" @change="loadReleases">
            <option value="">全部渠道</option>
            <option value="stable">stable</option>
            <option value="beta">beta</option>
          </select>
          <button type="button" class="btn btn-sm" @click="loadReleases">刷新</button>
        </div>
      </div>

      <div v-if="error" class="alert alert-danger" style="margin-bottom: 12px">{{ error }}</div>
      <div v-if="loading" class="empty-state">加载中...</div>
      <div v-else-if="releases.length === 0" class="empty-state">暂无数据</div>
      <div v-else class="table-wrap mobile-cards">
        <table class="data-table">
          <thead>
            <tr>
              <th>版本</th>
              <th>版本码</th>
              <th>渠道</th>
              <th>文件大小</th>
              <th>发布状态</th>
              <th>发布时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="rel in releases" :key="rel.id">
              <td data-label="版本" class="mono">{{ rel.version }}</td>
              <td data-label="版本码" class="tabular-nums">{{ rel.version_code }}</td>
              <td data-label="渠道">
                <span :class="rel.channel === 'stable' ? 'badge badge-accent' : 'badge badge-info'">
                  {{ rel.channel }}
                </span>
              </td>
              <td data-label="文件大小" class="tabular-nums">{{ formatBytes(rel.size_bytes) }}</td>
              <td data-label="发布状态">
                <span :class="rel.is_published ? 'badge badge-success' : 'badge badge-warning'">
                  {{ rel.is_published ? '已发布' : '待发布' }}
                </span>
              </td>
              <td data-label="发布时间" class="tabular-nums">{{ formatDateTime(rel.published_at) }}</td>
              <td data-label="操作" class="cell-actions">
                <button
                  v-if="!rel.is_published"
                  type="button"
                  class="btn btn-sm btn-warning"
                  @click="openPublishModal(rel)"
                  :data-testid="`publish-release-btn-${rel.id}`"
                >
                  发布上线
                </button>
                <span v-else style="color: var(--text-muted); font-size: 12px">已上线</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <ConfirmModal
      :open="publishModal.open"
      :title="`发布应用更新 (${publishModal.target?.version || ''})`"
      :description="`发布后，客户端在 ${publishModal.target?.channel || ''} 渠道检查更新时将立即获取该版本并校验其离线 Ed25519 签名。`"
      confirm-label="确认发布上线"
      tone="warning"
      :require-double-confirm="true"
      :loading="publishModal.loading"
      @cancel="publishModal.open = false"
      @confirm="handlePublishRelease"
    />
  </div>
</template>
