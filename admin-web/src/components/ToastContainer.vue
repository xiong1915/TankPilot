<script setup lang="ts">
import { useToastStore } from '@/stores/toast';

const toast = useToastStore();
</script>

<template>
  <div class="toast-stack" aria-live="polite">
    <div
      v-for="item in toast.items"
      :key="item.id"
      class="toast-item"
      :class="`toast-${item.type}`"
      @click="toast.remove(item.id)"
    >
      <span>{{ item.message }}</span>
    </div>
  </div>
</template>

<style scoped>
.toast-stack {
  position: fixed;
  right: 18px;
  bottom: 18px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  z-index: 1200;
  max-width: 380px;
}

.toast-item {
  padding: 10px 14px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-default);
  background: var(--bg-elevated);
  color: var(--text-primary);
  box-shadow: var(--shadow-modal);
  font-size: 13px;
  cursor: pointer;
}

.toast-success {
  border-color: rgba(34, 197, 94, 0.45);
}

.toast-warning {
  border-color: rgba(245, 158, 11, 0.45);
}

.toast-danger {
  border-color: rgba(239, 68, 68, 0.5);
  color: var(--danger);
}
</style>
