// API client — pure fetch, no axios (avoids Node http adapter on web)

const API_BASE_URL = process.env.EXPO_PUBLIC_BACKEND_URL || 'https://inventoryapp-hyoz.onrender.com';
const HUB_BASE_URL = process.env.EXPO_PUBLIC_HUB_URL || 'http://localhost:8000';

const API_HEADERS: Record<string, string> = {
    'Content-Type': 'application/json',
    'ngrok-skip-browser-warning': 'true',
};

// Never let a request hang forever — an unreachable Hub (firewall, wrong IP,
// Wi-Fi drop) should fail in seconds so the caller can fall back to cache.
const DEFAULT_TIMEOUT_MS = 12000;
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

const apiClient = {
    get: async (path: string) => {
        const response = await fetchWithTimeout(`${API_BASE_URL}${path}`, {
            method: 'GET',
            headers: API_HEADERS,
        }, DEFAULT_TIMEOUT_MS);
        if (!response.ok) {
            throw new Error(`Request failed (${response.status})`);
        }
        return { data: await response.json() };
    },
    post: async (path: string, body: any) => {
        const response = await fetchWithTimeout(`${API_BASE_URL}${path}`, {
            method: 'POST',
            headers: API_HEADERS,
            body: JSON.stringify(body),
        }, DEFAULT_TIMEOUT_MS);
        if (!response.ok) {
            throw new Error(`Request failed (${response.status})`);
        }
        return { data: await response.json() };
    },
};

const hubClient = {
    get: async (path: string) => {
        const response = await fetchWithTimeout(`${HUB_BASE_URL}${path}`, {
            method: 'GET',
            headers: { 'Content-Type': 'application/json' },
        }, HUB_TIMEOUT_MS);
        if (!response.ok) {
            const errorText = await response.text();
            throw new Error(`Hub request failed (${response.status}): ${errorText}`);
        }
        return { data: await response.json() };
    },
    post: async (path: string, body: any) => {
        const response = await fetchWithTimeout(`${HUB_BASE_URL}${path}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        }, HUB_TIMEOUT_MS);
        if (!response.ok) {
            const errorText = await response.text();
            throw new Error(`Hub request failed (${response.status}): ${errorText}`);
        }
        const data = await response.json();

        // Fire-and-forget presence heartbeat on successful transaction queue submission
        if (path === '/api/queue' && body?.employee_name) {
            sendHeartbeat(body.employee_name);
        }

        return { data };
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

export default apiClient;
export { API_BASE_URL, HUB_BASE_URL, hubClient };
