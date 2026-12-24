<script setup lang="ts">
import { ref, watch } from 'vue';

export interface ConfirmModalProps {
  open: boolean;
  title: string;
  description: string;
  confirmLabel?: string;
  tone?: 'primary' | 'warning' | 'danger';
  requireDoubleConfirm?: boolean;
  showReasonInput?: boolean;
  reasonLabel?: string;
  reasonPlaceholder?: string;
  showNumberInput?: boolean;
  numberLabel?: string;
  numberDefault?: number;
  numberMin?: number;
  loading?: boolean;
}

const props = withDefaults(defineProps<ConfirmModalProps>(), {
  confirmLabel: '确认执行',
  tone: 'danger',
  requireDoubleConfirm: true,
  showReasonInput: false,
  reasonLabel: '操作备注 / 原因（可选）',
  reasonPlaceholder: '请输入原因以记录至审计日志',
  showNumberInput: false,
  numberLabel: '天数',
  numberDefault: 30,
  numberMin: 1,
  loading: false,
});

const emit = defineEmits<{
  cancel: [];
  confirm: [payload: { reason: string; numberValue: number }];
}>();

const step = ref<1 | 2>(1);
const acknowledged = ref(false);
const reason = ref('');
const numberValue = ref(props.numberDefault);

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      step.value = 1;
      acknowledged.value = false;
      reason.value = '';
      numberValue.value = props.numberDefault;
    }
  },
);

function handlePrimaryClick(): void {
  if (props.showNumberInput && (!Number.isFinite(numberValue.value) || numberValue.value < props.numberMin)) {
    return;
  }
  if (props.requireDoubleConfirm && step.value === 1) {
    step.value = 2;
    return;
  }
  if (props.requireDoubleConfirm && !acknowledged.value) {
    return;
  }
  emit('confirm', {
    reason: reason.value.trim(),
    numberValue: Math.floor(numberValue.value),
  });
}
</script>

<template>
  <div v-if="open" class="modal-backdrop" role="dialog" aria-modal="true" :aria-label="title">
    <div class="modal-panel" data-testid="confirm-modal">
      <h3 class="modal-title">{{ title }}</h3>
      <p style="margin: 0 0 14px; color: var(--text-secondary); font-size: 13px">
        {{ description }}
      </p>

      <div v-if="showNumberInput" class="form-field" style="margin-bottom: 12px">
        <label class="form-label">{{ numberLabel }}</label>
        <input
          v-model.number="numberValue"
          type="number"
          class="input tabular-nums"
          :min="numberMin"
          :disabled="step === 2"
          data-testid="confirm-number-input"
        />
      </div>

      <div v-if="showReasonInput" class="form-field" style="margin-bottom: 12px">
        <label class="form-label">{{ reasonLabel }}</label>
        <input
          v-model="reason"
          type="text"
          class="input"
          :placeholder="reasonPlaceholder"
          :disabled="step === 2"
          data-testid="confirm-reason-input"
        />
      </div>

      <div v-if="requireDoubleConfirm && step === 2" class="alert alert-warning" style="margin-bottom: 12px">
        <div style="font-weight: 600; margin-bottom: 8px">二次安全确认</div>
        <label style="display: flex; align-items: flex-start; gap: 8px; cursor: pointer; font-size: 13px">
          <input
            v-model="acknowledged"
            type="checkbox"
            style="margin-top: 3px"
            data-testid="double-confirm-checkbox"
          />
          <span>我已核对目标对象与影响范围，确认立即执行此操作（将写入审计日志）。</span>
        </label>
      </div>

      <div class="modal-actions">
        <button type="button" class="btn" :disabled="loading" @click="emit('cancel')" data-testid="confirm-cancel-btn">
          取消
        </button>
        <button
          type="button"
          class="btn"
          :class="{
            'btn-danger': tone === 'danger',
            'btn-warning': tone === 'warning',
            'btn-primary': tone === 'primary',
          }"
          :disabled="loading || (requireDoubleConfirm && step === 2 && !acknowledged)"
          @click="handlePrimaryClick"
          data-testid="confirm-submit-btn"
        >
          <span v-if="loading">处理中...</span>
          <span v-else-if="requireDoubleConfirm && step === 1">下一步确认</span>
          <span v-else>{{ confirmLabel }}</span>
        </button>
      </div>
    </div>
  </div>
</template>
