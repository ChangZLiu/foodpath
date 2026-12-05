/** The /api/cms/* client. Types mirror backend/foodpath/cms/models.py and routes.py. */
import { signOut, token } from './auth';

/** '' on the web (same origin); the API's https URL inside the iOS app, which runs at capacitor://localhost. */
const API_BASE: string = import.meta.env.VITE_API_BASE_URL ?? '';

export interface Category { id: string; label: string; hint: string }
export interface Item { name: string; category: string; quantity: string; notes: string; source: 'manual' | 'photo' }
export interface Suggestion extends Item { confidence: 'high' | 'medium' | 'low' }
export interface SiteLink { site_id: string; name: string; city: string; address: string; zipcode: string; state: string }
/** A FoodPath food site (211 data) that has no CMS pantry yet. */
export interface FoodSite extends SiteLink { phone: string; provider: string }
export interface Pantry {
  pantry_id: string; name: string; site_id: string; address: string; created_at: string;
  last_list_date: string; last_updated_at: string; site: SiteLink | null; updated_today: boolean; staff?: number;
  open_today: boolean | null;          // null: FoodPath has no opening hours for it
  role?: 'admin' | 'owner' | 'staff';   // the caller's role here (only in /me)
}
export interface InventoryList {
  pantry_id: string; date: string; items: Item[]; note: string; updated_at: string; updated_by: string; photo_ids: string[];
}
export interface ListSummary { date: string; items: number; updated_at: string; categories: string[] }
export interface Me { user_id: string; is_admin: boolean; today: string; pantries: Pantry[] }
export type Role = 'owner' | 'staff';
export interface StaffMember { user_id: string; email: string; added_at: string; role: Role }
export interface Invite { invite_id: string; pantry_id: string; role: Role; email: string; created_by: string; created_at: string; expires_at: string }
export interface InvitePreview { pantry_name: string; pantry_place: string; role: Role; email: string; expires_at: string; has_account: boolean }
export interface Joined { pantry_id: string; pantry_name: string; role: Role; email: string; account_created: boolean }

export class ApiError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  const t = token();
  if (t) headers.Authorization = `Bearer ${t}`;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/api/cms${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError(0, 'No connection. Your changes are still on this page: try again when you are back online.');
  }
  if (res.status === 401) {
    signOut();
    throw new ApiError(401, 'Your session ended. Please sign in again.');
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = typeof data?.detail === 'string' ? data.detail
      : Array.isArray(data?.detail) ? 'Some entries are not valid: check names are filled in and quantities are short.' : `Error ${res.status}`;
    throw new ApiError(res.status, detail);
  }
  return data as T;
}

export const api = {
  me: () => call<Me>('GET', '/me'),
  categories: () => call<{ version: string; categories: Category[] }>('GET', '/categories'),
  lists: (pid: string) => call<{ pantry: Pantry; lists: ListSummary[]; open_dates: string[]; hours_known: boolean; hours: string[] }>('GET', `/pantries/${pid}/lists`),
  getList: (pid: string, date: string, latest = false) =>
    call<{ list: InventoryList; exact: boolean; photos: { photo_id: string; url: string }[] }>(
      'GET', `/pantries/${pid}/lists/${date}${latest ? '?fallback=latest' : ''}`),
  putList: (pid: string, date: string, body: { items: Item[]; note: string; photo_ids: string[] }) =>
    call<{ list: InventoryList; pantry: Pantry }>('PUT', `/pantries/${pid}/lists/${date}`, body),
  newPhoto: (pid: string, contentType: string) =>
    call<{ photo_id: string; upload: { url: string; fields: Record<string, string> } }>('POST', `/pantries/${pid}/photos`, { content_type: contentType }),
  extract: (pid: string, photoId: string, hint: string) =>
    call<{ items: Suggestion[]; photo_note: string; model: string }>('POST', `/pantries/${pid}/photos/${photoId}/extract`, { hint }),
  overview: () => call<{ today: string; pantries: Pantry[]; sites: FoodSite[] }>('GET', '/overview'),
  createPantry: (b: { name: string; site_id: string; address: string }) => call<Pantry>('POST', '/pantries', b),
  updatePantry: (pid: string, b: { name: string; site_id: string; address: string }) => call<Pantry>('PUT', `/pantries/${pid}`, b),
  deletePantry: (pid: string) => call<{ deleted: boolean }>('DELETE', `/pantries/${pid}`),
  staff: (pid: string) => call<{ staff: StaffMember[] }>('GET', `/pantries/${pid}/staff`),
  invites: (pid: string) => call<{ invites: Invite[] }>('GET', `/pantries/${pid}/invites`),
  createInvite: (pid: string, b: { role: Role; email: string }) => call<Invite & { token: string }>('POST', `/pantries/${pid}/invites`, b),
  cancelInvite: (pid: string, id: string) => call<{ cancelled: boolean }>('DELETE', `/pantries/${pid}/invites/${encodeURIComponent(id)}`),
  previewInvite: (t: string) => call<InvitePreview>('GET', `/invites/${encodeURIComponent(t)}`),
  register: (t: string, password: string) => call<Joined>('POST', `/invites/${encodeURIComponent(t)}/register`, { password }),
  acceptInvite: (t: string) => call<Joined>('POST', `/invites/${encodeURIComponent(t)}/accept`, {}),
  removeStaff: (pid: string, uid: string) => call<{ removed: boolean }>('DELETE', `/pantries/${pid}/staff/${encodeURIComponent(uid)}`),
  sites: (q: string) => call<{ sites: SiteLink[] }>('GET', `/sites?q=${encodeURIComponent(q)}`),
};

/** Posts the file to the presigned S3 form (or the local stand-in). The file field must come last for S3. */
export async function uploadPhoto(upload: { url: string; fields: Record<string, string> }, blob: Blob): Promise<void> {
  const form = new FormData();
  Object.entries(upload.fields).forEach(([k, v]) => form.append(k, v));
  form.append('file', blob, 'photo');
  const headers: Record<string, string> = {};
  const t = token();
  if (upload.url.startsWith('/api/') && t) headers.Authorization = `Bearer ${t}`;   // local stand-in only; S3 is signed by the form
  let res: Response;
  try {
    res = await fetch(upload.url, { method: 'POST', body: form, headers });
  } catch {
    throw new ApiError(0, 'The photo could not be uploaded. Check the connection and try again.');
  }
  if (!res.ok) throw new ApiError(res.status, res.status === 400 ? 'That photo is too large even after shrinking.' : 'The photo upload failed.');
}

/** The link to hand to the invited person. Hash routing, so the static host needs nothing extra. */
export const inviteLink = (token: string) =>
  `${import.meta.env.VITE_PUBLIC_URL || window.location.origin}${import.meta.env.BASE_URL}#/invite/${token}`;
