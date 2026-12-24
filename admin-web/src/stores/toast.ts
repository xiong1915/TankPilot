import { defineStore } from 'pinia';
import { ref } from 'vue';

export interface ToastItem {
  id: number;
  type: 'info' | 'success' | 'warning' | 'danger';
  message: string;
}

export const useToastStore = defineStore('toast', () => {
  const items = ref<ToastItem[]>([]);
  let nextId = 1;

  function push(type: ToastItem['type'], message: string, durationMs = 4200): void {
    const id = nextId++;
    items.value.push({ id, type, message });
    if (durationMs > 0) {
      setTimeout(() => remove(id), durationMs);
    }
  }

  function remove(id: number): void {
    items.value = items.value.filter((item) => item.id !== id);
  }

  return {
    items,
    push,
    remove,
    info: (m: string) => push('info', m),
    success: (m: string) => push('success', m),
    warning: (m: string) => push('warning', m),
    danger: (m: string) => push('danger', m, 6000),
  };
});
