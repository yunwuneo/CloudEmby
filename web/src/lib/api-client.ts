import type {
  ConnectionTestResponse,
  Drive115AuthStartRequest,
  Drive115AuthStartResponse,
  Drive115AuthStatusResponse,
  DriveBaiduAuthStartRequest,
  DriveBaiduAuthStartResponse,
  DriveBaiduAuthStatusResponse,
  DriveBrowseResponse,
  DriveCreateRequest,
  DriveItem,
  DriveListResponse,
  DriveTestRequest,
  DriveTestResponse,
  DriveUpdateRequest,
  LibraryCreateRequest,
  LibraryItem,
  LibraryListResponse,
  LibraryScanResponse,
  LibraryScrapeRequest,
  LibraryUpdateRequest,
  LlmTestRequest,
  MediaDetailItem,
  MediaListResponse,
  MediaPatchRequest,
  MediaQueryParams,
  MediaScrapeRequest,
  MediaScrapeResponse,
  MountCreateRequest,
  MountItem,
  MountUpdateRequest,
  OkResponse,
  ScanTaskItem,
  ScanTaskListResponse,
  ScanTriggerRequest,
  ScrapeTaskItem,
  ScrapeTaskListResponse,
  SettingsResponse,
  SettingsUpdateRequest,
  TmdbCandidateItem,
  TmdbOverrideRequest,
  TmdbSearchResponse,
  TmdbTestRequest,
} from '../types/admin';

export const ADMIN_TOKEN_KEY = 'cloudemby_admin_token';

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

export function getAdminToken(): string | null {
  try {
    return window.localStorage.getItem(ADMIN_TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setAdminToken(token: string): void {
  try {
    window.localStorage.setItem(ADMIN_TOKEN_KEY, token);
  } catch {
    // Ignore storage quota / privacy errors
  }
}

export function clearAdminToken(): void {
  try {
    window.localStorage.removeItem(ADMIN_TOKEN_KEY);
  } catch {
    // Ignore storage errors
  }
}

type UnauthorizedHandler = () => void;
let unauthorizedHandler: UnauthorizedHandler | null = null;

export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler;
}

interface RequestOptions extends Omit<RequestInit, 'body'> {
  body?: unknown;
  auth?: boolean;
}

function extractErrorDetail(payload: unknown, fallback: string): string {
  if (!payload || typeof payload !== 'object') return fallback;
  const detail = (payload as { detail?: unknown }).detail;
  if (typeof detail === 'string' && detail.trim()) {
    return detail;
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: unknown; loc?: unknown };
    if (first && typeof first.msg === 'string') {
      const loc = Array.isArray(first.loc) ? first.loc.slice(1).join('.') : '';
      return loc ? `${loc}: ${first.msg}` : first.msg;
    }
  }
  return fallback;
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, auth = true, headers: initHeaders, ...rest } = options;

  const headers = new Headers(initHeaders);
  if (!headers.has('Accept')) {
    headers.set('Accept', 'application/json');
  }
  if (body !== undefined && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  if (auth) {
    const token = getAdminToken();
    if (token) {
      headers.set('Authorization', `Bearer ${token}`);
    }
  }

  let response: Response;
  try {
    response = await fetch(path, {
      ...rest,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(0, '无法连接服务端，请检查网络或服务状态');
  }

  if (response.status === 401 && auth) {
    clearAdminToken();
    unauthorizedHandler?.();
    let detail = '登录状态已过期，请重新登录';
    try {
      const json = (await response.json()) as unknown;
      detail = extractErrorDetail(json, detail);
    } catch {
      // keep default message
    }
    throw new ApiError(401, detail);
  }

  const contentType = response.headers.get('content-type') ?? '';
  const isJson = contentType.includes('application/json');

  if (!response.ok) {
    let detail = `请求失败 (HTTP ${response.status})`;
    if (isJson) {
      try {
        const json = (await response.json()) as unknown;
        detail = extractErrorDetail(json, detail);
      } catch {
        // keep fallback
      }
    } else {
      try {
        const text = await response.text();
        if (text.trim()) detail = text.slice(0, 180);
      } catch {
        // keep fallback
      }
    }
    throw new ApiError(response.status, detail);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  if (!isJson) {
    throw new ApiError(
      response.status,
      `服务端返回了非 JSON 响应（${contentType || 'unknown'}），请检查服务状态或反向代理配置`,
    );
  }

  return (await response.json()) as T;
}

export async function fetchAdminBlob(url: string, signal?: AbortSignal): Promise<Blob> {
  if (!url.startsWith('/api/admin/')) {
    throw new ApiError(400, '非法代理资源地址');
  }
  const headers = new Headers();
  const token = getAdminToken();
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  let response: Response;
  try {
    response = await fetch(url, { headers, signal });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
    throw new ApiError(0, '无法连接服务端，请检查网络或服务状态');
  }

  if (!response.ok) {
    throw new ApiError(response.status, `加载资源失败 (HTTP ${response.status})`);
  }

  return response.blob();
}

export function buildQuery(params: Record<string, string | number | boolean | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    sp.set(key, String(value));
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : '';
}

export function getErrorMessage(error: unknown, fallback = '操作失败，请稍后重试'): string {
  if (error instanceof ApiError) return error.detail;
  if (error instanceof Error && error.message) return error.message;
  return fallback;
}

export const api = {
  drives: {
    list: () => apiRequest<DriveListResponse>('/api/admin/drives'),
    create: (payload: DriveCreateRequest) =>
      apiRequest<DriveItem>('/api/admin/drives', { method: 'POST', body: payload }),
    update: (driveId: string, payload: DriveUpdateRequest) =>
      apiRequest<DriveItem>(`/api/admin/drives/${driveId}`, { method: 'PUT', body: payload }),
    delete: (driveId: string) =>
      apiRequest<void>(`/api/admin/drives/${driveId}`, { method: 'DELETE' }),
    test: (payload: DriveTestRequest) =>
      apiRequest<DriveTestResponse>('/api/admin/drives/test', { method: 'POST', body: payload }),
    testById: (driveId: string) =>
      apiRequest<DriveTestResponse>(`/api/admin/drives/${driveId}/test`, { method: 'POST' }),
    browse: (driveId: string, path: string, externalId?: string) =>
      apiRequest<DriveBrowseResponse>(
        `/api/admin/drives/${driveId}/browse${buildQuery({ path, external_id: externalId })}`,
      ),
    start115Auth: (payload: Drive115AuthStartRequest) =>
      apiRequest<Drive115AuthStartResponse>('/api/admin/drives/115/auth/start', {
        method: 'POST',
        body: payload,
      }),
    poll115AuthStatus: (sessionId: string) =>
      apiRequest<Drive115AuthStatusResponse>(
        `/api/admin/drives/115/auth/sessions/${encodeURIComponent(sessionId)}/status`,
      ),
    cancel115Auth: (sessionId: string) =>
      apiRequest<OkResponse>(
        `/api/admin/drives/115/auth/sessions/${encodeURIComponent(sessionId)}`,
        { method: 'DELETE' },
      ),
    startBaiduAuth: (payload: DriveBaiduAuthStartRequest) =>
      apiRequest<DriveBaiduAuthStartResponse>('/api/admin/drives/baidu/auth/start', {
        method: 'POST',
        body: payload,
      }),
    pollBaiduAuthStatus: (sessionId: string) =>
      apiRequest<DriveBaiduAuthStatusResponse>(
        `/api/admin/drives/baidu/auth/sessions/${encodeURIComponent(sessionId)}/status`,
      ),
    cancelBaiduAuth: (sessionId: string) =>
      apiRequest<OkResponse>(
        `/api/admin/drives/baidu/auth/sessions/${encodeURIComponent(sessionId)}`,
        { method: 'DELETE' },
      ),
  },
  libraries: {
    list: () => apiRequest<LibraryListResponse>('/api/admin/libraries'),
    create: (payload: LibraryCreateRequest) =>
      apiRequest<LibraryItem>('/api/admin/libraries', { method: 'POST', body: payload }),
    update: (libraryId: string, payload: LibraryUpdateRequest) =>
      apiRequest<LibraryItem>(`/api/admin/libraries/${libraryId}`, { method: 'PUT', body: payload }),
    delete: (libraryId: string) =>
      apiRequest<void>(`/api/admin/libraries/${libraryId}`, { method: 'DELETE' }),
    createMount: (libraryId: string, payload: MountCreateRequest) =>
      apiRequest<MountItem>(`/api/admin/libraries/${libraryId}/mounts`, {
        method: 'POST',
        body: payload,
      }),
    updateMount: (mountId: string, payload: MountUpdateRequest) =>
      apiRequest<MountItem>(`/api/admin/mounts/${mountId}`, {
        method: 'PATCH',
        body: payload,
      }),
    deleteMount: (mountId: string) =>
      apiRequest<void>(`/api/admin/mounts/${mountId}`, { method: 'DELETE' }),
    triggerMountScan: (mountId: string, payload?: ScanTriggerRequest) =>
      apiRequest<ScanTaskItem>(`/api/admin/mounts/${mountId}/scan`, {
        method: 'POST',
        ...(payload ? { body: payload } : {}),
      }),
    triggerLibraryScan: (libraryId: string, payload?: ScanTriggerRequest) =>
      apiRequest<LibraryScanResponse>(`/api/admin/libraries/${libraryId}/scan`, {
        method: 'POST',
        ...(payload ? { body: payload } : {}),
      }),
    triggerScrape: (libraryId: string, payload?: LibraryScrapeRequest) =>
      apiRequest<ScrapeTaskItem>(`/api/admin/libraries/${libraryId}/scrape`, {
        method: 'POST',
        ...(payload ? { body: payload } : {}),
      }),
    listScanTasks: (limit = 30) =>
      apiRequest<ScanTaskListResponse>(`/api/admin/scan-tasks${buildQuery({ limit })}`),
  },
  scrapeTasks: {
    list: (params?: { active_only?: boolean; limit?: number }) =>
      apiRequest<ScrapeTaskListResponse>(
        `/api/admin/scrape-tasks${buildQuery(params ?? {})}`,
      ),
    get: (taskId: string) =>
      apiRequest<ScrapeTaskItem>(`/api/admin/scrape-tasks/${taskId}`),
  },
  media: {
    list: (params?: MediaQueryParams) =>
      apiRequest<MediaListResponse>(
        `/api/admin/media${buildQuery((params ?? {}) as Record<string, string | number | boolean | undefined | null>)}`,
      ),
    detail: (itemId: string) =>
      apiRequest<MediaDetailItem>(`/api/admin/media/${itemId}`),
    patch: (itemId: string, payload: MediaPatchRequest) =>
      apiRequest<MediaDetailItem>(`/api/admin/media/${itemId}`, {
        method: 'PATCH',
        body: payload,
      }),
    scrape: (itemId: string, payload?: MediaScrapeRequest) =>
      apiRequest<MediaScrapeResponse>(`/api/admin/media/${itemId}/scrape`, {
        method: 'POST',
        ...(payload ? { body: payload } : {}),
      }),
    overrideTmdb: (itemId: string, payload: TmdbOverrideRequest) =>
      apiRequest<MediaScrapeResponse>(`/api/admin/media/${itemId}/tmdb-override`, {
        method: 'POST',
        body: payload,
      }),
  },
  tmdb: {
    search: (params: { q: string; media_type: 'movie' | 'tv'; year?: number }) =>
      apiRequest<TmdbSearchResponse>(`/api/admin/tmdb/search${buildQuery(params)}`),
    getItem: (mediaType: 'movie' | 'tv', tmdbId: number) =>
      apiRequest<TmdbCandidateItem>(`/api/admin/tmdb/item/${mediaType}/${tmdbId}`),
  },
  settings: {
    get: () => apiRequest<SettingsResponse>('/api/admin/settings'),
    update: (payload: SettingsUpdateRequest) =>
      apiRequest<SettingsResponse>('/api/admin/settings', {
        method: 'PUT',
        body: payload,
      }),
    testTmdb: (payload: TmdbTestRequest) =>
      apiRequest<ConnectionTestResponse>('/api/admin/settings/test-tmdb', {
        method: 'POST',
        body: payload,
      }),
    testLlm: (payload: LlmTestRequest) =>
      apiRequest<ConnectionTestResponse>('/api/admin/settings/test-llm', {
        method: 'POST',
        body: payload,
      }),
  },
};
