import { createRouter, createWebHistory } from 'vue-router';
import { useAuthStore } from '@/stores/auth';
import LoginView from '@/views/LoginView.vue';
import OverviewView from '@/views/OverviewView.vue';
import BatchesLicensesView from '@/views/BatchesLicensesView.vue';
import ActivationsDevicesView from '@/views/ActivationsDevicesView.vue';
import AuditMetricsView from '@/views/AuditMetricsView.vue';
import ReleasesView from '@/views/ReleasesView.vue';
import TermsView from '@/views/TermsView.vue';

export const routes = [
  { path: '/login', name: 'login', component: LoginView, meta: { public: true } },
  { path: '/', name: 'overview', component: OverviewView },
  { path: '/batches', name: 'batches', component: BatchesLicensesView },
  { path: '/activations', name: 'activations', component: ActivationsDevicesView },
  { path: '/audit', name: 'audit', component: AuditMetricsView },
  { path: '/releases', name: 'releases', component: ReleasesView },
  { path: '/terms', name: 'terms', component: TermsView },
];

export const router = createRouter({
  history: createWebHistory(),
  routes,
});

router.beforeEach(async (to) => {
  const auth = useAuthStore();
  if (!auth.initialized) {
    await auth.fetchMe();
  }
  if (!to.meta.public && !auth.isAuthenticated) {
    return { path: '/login' };
  }
  if (to.path === '/login' && auth.isAuthenticated && auth.isTotpEnabled && to.query.step !== 'totp-setup') {
    return { path: '/' };
  }
  return true;
});

export default router;
