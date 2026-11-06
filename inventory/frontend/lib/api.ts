// API client — pure fetch, no axios (avoids Node http adapter on web)
import storage from '../utils/storage';

// The Access Hub is the only backend. The Google-Sheets server that used to
// live at EXPO_PUBLIC_BACKEND_URL is gone: its sheets stopped being written
// when submissions moved to the Hub queue, so it had degraded to serving
// near-empty data (30 MTO rows against 2,894 transactions in Access).
// Empty default = same-origin: in production the Hub serves this app, so
// requests go to its own origin (`/api/...`). Dev overrides via
// EXPO_PUBLIC_HUB_URL in inventory/frontend/.env to point at a running Hub.
const HUB_BASE_URL = process.env.EXPO_PUBLIC_HUB_URL ?? '';

const API_HEADERS: Record<string, string> = {
    'Content-Type': 'application/json',
    'ngrok-skip-browser-warning': 'true',
};

// ── worker session ────────────────────────────────────────────────────────
// POST /api/auth/login returns a signed `token`; the Hub's worker endpoints
// (queue, inventory, parts, projects, stats) read it as `Authorization:
// Bearer ...`. The app used to throw it away, so every write arrived
// unauthenticated — the Hub logged each one as a warning and kept
// REQUIRE_WORKER_AUTH off precisely because turning it on would have locked
// out the whole shop floor. Sending it is what lets that flag go on.
const TOKEN_KEY = 'worker_token';
let authToken: string | null = null;

/** Called after a successful login; persists so a reload stays signed in. */
export async function setAuthToken(token: string | null): Promise<void> {
    authToken = token || null;
    if (token) await storage.setItem(TOKEN_KEY, token);
    else await storage.removeItem(TOKEN_KEY);
}

/** Re-reads the stored token into memory. Called once at app start. */
export async function restoreAuthToken(): Promise<string | null> {
    try {
        authToken = await storage.getItem(TOKEN_KEY);
    } catch {
        authToken = null;
    }
    return authToken;
}

export function getAuthToken(): string | null {
    return authToken;
}

// Never let a request hang forever — an unreachable Hub (firewall, wrong IP,
// Wi-Fi drop) should fail in seconds so the caller can fall back to cache.
const HUB_TIMEOUT_MS = 8000;

async function fetchWithTimeout(url: string, init: RequestInit, timeoutMs: number) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    try {
        return await fetch(url, { ...init, signal: ctrl.signal });
    } finally {
        clearTimeout(timer);
    }
}

/**
 * Error thrown by hubClient. Carries the HTTP status and the Hub's `detail`
 * message so callers can tell "wrong PIN" (401) from "locked out" (429) from
 * "Hub unreachable" (status 0). The old Sheets client threw a bare Error, so the
 * `error.response?.status` checks written against it never matched and every
 * failure collapsed into one generic message.
 */
export class HubError extends Error {
    status: number;
    detail: string;
    constructor(status: number, detail: string) {
        super(detail || `Hub request failed (${status})`);
        this.name = 'HubError';
        this.status = status;
        this.detail = detail;
    }
}

/** True when the request never reached the Hub (offline, wrong IP, timeout). */
export function isOffline(error: any): boolean {
    return error instanceof HubError && error.status === 0;
}

async function hubRequest(method: string, path: string, body?: any) {
    let response: Response;
    try {
        response = await fetchWithTimeout(`${HUB_BASE_URL}${path}`, {
            method,
            headers: {
                ...API_HEADERS,
                ...(authToken ? { Authorization: `Bearer ${authToken}` } : {}),
            },
            ...(body === undefined ? {} : { body: JSON.stringify(body) }),
        }, HUB_TIMEOUT_MS);
    } catch {
        // Network failure or the AbortController timeout — the Hub was never reached.
        throw new HubError(0, 'Could not reach the Hub.');
    }

    if (!response.ok) {
        let detail = '';
        try {
            const parsed = await response.json();
            detail = typeof parsed?.detail === 'string' ? parsed.detail : JSON.stringify(parsed);
        } catch {
            detail = await response.text().catch(() => '');
        }
        throw new HubError(response.status, detail);
    }
    return { data: await response.json() };
}

const hubClient = {
    get: (path: string) => hubRequest('GET', path),
    put: (path: string, body: any) => hubRequest('PUT', path, body),
    patch: (path: string, body: any) => hubRequest('PATCH', path, body),
    delete: (path: string) => hubRequest('DELETE', path),
    post: async (path: string, body: any) => {
        const result = await hubRequest('POST', path, body);

        // Fire-and-forget presence heartbeat on successful transaction queue submission
        if (path === '/api/queue' && body?.employee_name) {
            sendHeartbeat(body.employee_name);
        }

        return result;
    },
};

/**
 * Generates a client transaction UUID using standard crypto.randomUUID()
 * with fallback for older environments.
 */
export function generateTxnId(): string {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
        return crypto.randomUUID();
    }
    return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
        const r = (Math.random() * 16) | 0;
        const v = c === 'x' ? r : (r & 0x3) | 0x8;
        return v.toString(16);
    });
}

/**
 * Fire-and-forget presence heartbeat to the Access Hub.
 * Silently catches errors to never disrupt the worker app.
 */
export async function sendHeartbeat(employeeName: string): Promise<void> {
    if (!employeeName || !employeeName.trim()) return;
    try {
        await hubClient.post('/api/heartbeat', { employee_name: employeeName.trim() });
    } catch {
        // Fire-and-forget: silently ignore errors so offline/unreachable hub never interrupts user
    }
}

/**
 * URL for a part's image, served by the Access Hub from the company share
 * (with an on-disk cache + ETag). Returns 404 if the part has no picture.
 */
export function partImageUrl(cbfPartNo: string): string {
    return `${HUB_BASE_URL}/api/parts/${encodeURIComponent(cbfPartNo)}/image`;
}

export { HUB_BASE_URL, hubClient };
