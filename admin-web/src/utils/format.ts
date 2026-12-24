import type { ActivationAction, LicenseStatus, LicenseType, TermsStatus } from '@/types/api';

export const LICENSE_TYPE_LABELS: Record<LicenseType, string> = {
  day: '天卡 (1天)',
  week: '周卡 (7天)',
  month: '月卡 (30天)',
  quarter: '季卡 (90天)',
  year: '年卡 (365天)',
  permanent: '永久授权',
  custom: '自定义天数',
};

export const LICENSE_STATUS_LABELS: Record<LicenseStatus, string> = {
  unused: '未使用',
  active: '已激活',
  revoked: '已撤销',
  expired: '已过期',
  disabled: '已禁用',
};

export const ACTIVATION_ACTION_LABELS: Record<ActivationAction, string> = {
  activate: '首次激活',
  idempotent_recover: '同机幂等恢复',
  reinstall_recover: '同机重装恢复',
  rebind: '管理员换绑',
  revoke: '撤销授权',
  disable: '禁用授权',
  enable: '启用授权',
  extend: '授权延期',
};

export const TERMS_STATUS_LABELS: Record<TermsStatus, string> = {
  draft: '草稿',
  published: '已发布',
  archived: '已归档',
};

export function licenseStatusBadgeClass(status: LicenseStatus): string {
  switch (status) {
    case 'active':
      return 'badge badge-success';
    case 'unused':
      return 'badge badge-info';
    case 'disabled':
      return 'badge badge-warning';
    case 'revoked':
    case 'expired':
      return 'badge badge-danger';
    default:
      return 'badge badge-neutral';
  }
}

export function termsStatusBadgeClass(status: TermsStatus): string {
  switch (status) {
    case 'published':
      return 'badge badge-success';
    case 'draft':
      return 'badge badge-warning';
    case 'archived':
    default:
      return 'badge badge-neutral';
  }
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || Number.isNaN(bytes)) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function triggerBrowserDownload(filename: string, content: string, mimeType = 'text/plain;charset=utf-8'): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}
