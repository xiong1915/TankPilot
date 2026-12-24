<script setup lang="ts">
import { computed, ref } from 'vue';
import type { Batch } from '@/types/api';
import { triggerBrowserDownload } from '@/utils/format';

const props = defineProps<{
  open: boolean;
  batch: Batch | null;
  codes: string[];
}>();

const emit = defineEmits<{
  close: [];
}>();

const copied = ref(false);
const hasExportedOrCopied = ref(false);

const joinedCodes = computed(() => props.codes.join('\n'));

async function copyAll(): Promise<void> {
  if (!joinedCodes.value) return;
  try {
    await navigator.clipboard.writeText(joinedCodes.value);
    copied.value = true;
    hasExportedOrCopied.value = true;
    setTimeout(() => {
      copied.value = false;
    }, 2500);
  } catch {
    copied.value = false;
  }
}

function downloadTxt(): void {
  if (!joinedCodes.value) return;
  const safeName = (props.batch?.name || 'tankpilot-codes').replace(/[^a-zA-Z0-9_-]+/g, '_');
  triggerBrowserDownload(`${safeName}_codes_ONCE.txt`, joinedCodes.value, 'text/plain;charset=utf-8');
  hasExportedOrCopied.value = true;
}
</script>

<template>
  <div v-if="open" class="modal-backdrop" role="dialog" aria-modal="true" aria-label="一次性激活码展示">
    <div class="modal-panel modal-panel-lg" data-testid="one-time-codes-modal">
      <h3 class="modal-title">明文激活码（仅展示一次）</h3>
      <div class="alert alert-danger" style="margin-bottom: 14px">
        <strong>安全警告：</strong>服务端仅保存激活码的 HMAC-SHA256 摘要，不存储明文。
        <strong>关闭此弹窗后将无法再次查看或找回这些明文激活码</strong>，请立即复制或下载保存！
      </div>

      <div v-if="batch" style="font-size: 12.5px; color: var(--text-secondary); margin-bottom: 10px">
        批次：<strong style="color: var(--text-primary)">{{ batch.name }}</strong> ·
        共 <span class="tabular-nums">{{ codes.length }}</span> 枚
      </div>

      <textarea
        class="textarea mono"
        readonly
        rows="10"
        :value="joinedCodes"
        data-testid="one-time-codes-textarea"
      />

      <div class="modal-actions" style="justify-content: space-between; flex-wrap: wrap">
        <div class="toolbar">
          <button type="button" class="btn" @click="copyAll" data-testid="copy-codes-btn">
            {{ copied ? '已复制全部激活码' : '复制全部' }}
          </button>
          <button type="button" class="btn" @click="downloadTxt" data-testid="download-codes-btn">
            下载 .txt 文件
          </button>
        </div>
        <button type="button" class="btn btn-primary" @click="emit('close')" data-testid="close-codes-modal-btn">
          {{ hasExportedOrCopied ? '我已保存，关闭窗口' : '关闭（确认已妥善保存）' }}
        </button>
      </div>
    </div>
  </div>
</template>
