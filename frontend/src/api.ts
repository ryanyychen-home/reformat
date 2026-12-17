import type { components } from './api.generated';

export type Capabilities = components['schemas']['Capabilities'];
export type Job = components['schemas']['Job'];
export type IconRequest = components['schemas']['IconRequest'];
export type ConvertRequest = components['schemas']['ConvertRequest'];

async function checked(response: Response): Promise<Response> {
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(typeof error?.detail === 'string' ? error.detail : `Request failed (${response.status})`);
  }
  return response;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await checked(await fetch(`/api${path}`, { credentials: 'same-origin', ...init }));
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const api = {
  capabilities: () => request<Capabilities>('/capabilities'),
  session: () => request<components['schemas']['SessionInfo']>('/session', { method: 'POST' }),
  jobs: () => request<components['schemas']['JobList']>('/jobs'),
  upload: (file: File, operation: "image_to_image" | "app_icons" = "image_to_image") => request<Job>('/images', {
    method: 'POST', body: file,
    headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': encodeURIComponent(file.name), 'X-Operation': operation },
  }),
  convert: (id: string, options: ConvertRequest) => request<Job>(`/jobs/${id}/convert`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(options),
  }),
  icons: (id: string, options: IconRequest) => request<Job>(`/jobs/${id}/icons`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(options),
  }),
  estimate: (id: string, options: ConvertRequest) => request<Job>(`/jobs/${id}/estimate`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(options),
  }),
  cancel: (id: string) => request<Job>(`/jobs/${id}/cancel`, { method: 'POST' }),
  retry: (id: string) => request<Job>(`/jobs/${id}/retry`, { method: 'POST' }),
  delete: (id: string) => request<void>(`/jobs/${id}`, { method: 'DELETE' }),
  zip: async (ids: string[], originalIds: string[] = []) => {
    const response = await checked(await fetch('/api/downloads', {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ job_ids: ids, original_ids: originalIds }),
    }));
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = url;
    const disposition = response.headers.get('Content-Disposition') ?? '';
    const encoded = disposition.match(/filename\*=utf-8''([^;]+)/i);
    const plain = disposition.match(/filename="([^"]+)"/i);
    link.download = encoded ? decodeURIComponent(encoded[1]) : plain?.[1] ?? 'reformat-images.zip'; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  },
};
