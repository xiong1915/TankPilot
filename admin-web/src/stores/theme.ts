import { defineStore } from 'pinia';
import { ref } from 'vue';

export type ThemeMode = 'dark' | 'light';

const STORAGE_KEY = 'tankpilot_admin_theme';

export const useThemeStore = defineStore('theme', () => {
  const saved = typeof localStorage !== 'undefined' ? localStorage.getItem(STORAGE_KEY) : null;
  const mode = ref<ThemeMode>(saved === 'light' ? 'light' : 'dark');

  function applyTheme(next: ThemeMode): void {
    mode.value = next;
    if (typeof document !== 'undefined') {
      document.documentElement.setAttribute('data-theme', next);
    }
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(STORAGE_KEY, next);
    }
  }

  function toggle(): void {
    applyTheme(mode.value === 'dark' ? 'light' : 'dark');
  }

  applyTheme(mode.value);

  return {
    mode,
    applyTheme,
    toggle,
  };
});
