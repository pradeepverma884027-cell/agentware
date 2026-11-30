function normalizeApiBaseUrl(raw?: string): string {
  const trimmed = (raw ?? '').trim();
  const defaultBase = import.meta.env.DEV ? '/api/v1' : 'http://127.0.0.1:8001/api/v1';
  const cleaned = (trimmed || defaultBase).replace(/\/+$/, '');
  return cleaned.endsWith('/api/v1') ? cleaned : `${cleaned}/api/v1`;
}

export const API_BASE_URL = normalizeApiBaseUrl(import.meta.env.VITE_API_URL);
export const API_ORIGIN = API_BASE_URL.replace(/\/api\/v1$/, '');
