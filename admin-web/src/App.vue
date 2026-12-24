<script setup lang="ts">
import { computed, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import AdminLayout from '@/components/AdminLayout.vue';
import ToastContainer from '@/components/ToastContainer.vue';
import { useAuthStore } from '@/stores/auth';
import { useThemeStore } from '@/stores/theme';

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
useThemeStore();

const isLoginRoute = computed(() => route.path === '/login');

watch(
  () => auth.isAuthenticated,
  (authed) => {
    if (!authed && auth.initialized && route.path !== '/login') {
      router.replace('/login');
    }
  },
);
</script>

<template>
  <template v-if="isLoginRoute">
    <RouterView />
  </template>
  <AdminLayout v-else>
    <RouterView />
  </AdminLayout>
  <ToastContainer />
</template>
