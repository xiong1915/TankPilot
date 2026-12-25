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
      <span class="toast-bar" />
      <span class="toast-msg">{{ item.message }}</span>
    </div>
  </div>
</template>

<style scoped>
.toast-stack {
  position: fixed;
  right: 22px;
  bottom: 22px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  z-index: 1200;
  max-width: 400px;
}

.toast-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 15px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-default);
  background: var(--bg-surface);
  color: var(--text-primary);
  box-shadow: var(--shadow-modal), var(--surface-highlight);
  font-size: 13px;
  line-height: 1.45;
  cursor: pointer;
  overflow: hidden;
}

.toast-bar {
  width: 3px;
  align-self: stretch;
  border-radius: 999px;
  background: var(--accent);
  flex-shrink: 0;
}

.toast-msg {
  flex: 1;
}

.toast-success .toast-bar {
  background: var(--success);
}

.toast-warning .toast-bar {
  background: var(--warning);
}

.toast-danger .toast-bar {
  background: var(--danger);
}

.toast-danger {
  border-color: rgba(239, 68, 68, 0.42);
}

.toast-info .toast-bar {
  background: var(--info);
}

@media (max-width: 920px) {
  .toast-stack {
    left: 14px;
    right: 14px;
    bottom: calc(74px + env(safe-area-inset-bottom, 0px));
    max-width: none;
  }
}
</style>
