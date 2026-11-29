/**
 * Durable local outbox for transaction submissions.
 *
 * Every requisition / receiving / MTO / inventory submit is written here FIRST
 * (AsyncStorage), then pushed to the Access Hub's /api/queue. If the Hub is
 * unreachable (roaming worker drops Wi-Fi), the item stays queued on the device
 * and is retried automatically — nothing is lost, and the user still sees a
 * success confirmation because the submission is durably recorded.
 *
 * Each item carries ONE stable client_txn_id, minted at enqueue time and reused
 * on every retry, so the Hub's idempotency check collapses duplicates.
 */
import storage from '../utils/storage';
import { hubClient, generateTxnId } from './api';

const KEY = 'outbox_v1';

export type OutboxTxType = 'requisition' | 'receiving' | 'mto' | 'inventory';

export interface OutboxItem {
    id: string;                 // local-only id
    client_txn_id: string;      // stable across retries -> Hub idempotency
    transaction_type: OutboxTxType;
    employee_name: string;
    payload: any;
    created_at: string;
    attempts: number;
    last_error?: string;
    hold?: boolean;             // inventory counts only: save as a draft to review and submit later
}

export interface EnqueueInput {
    transaction_type: OutboxTxType;
    employee_name: string;
    payload: any;
    hold?: boolean;
}

let flushing = false;
const listeners = new Set<() => void>();

export function subscribe(fn: () => void): () => void {
    listeners.add(fn);
    return () => listeners.delete(fn);
}
function notify() {
    listeners.forEach((l) => {
        try { l(); } catch { /* listener errors must not break the outbox */ }
    });
}

async function read(): Promise<OutboxItem[]> {
    try {
        const raw = await storage.getItem(KEY);
        const parsed = raw ? JSON.parse(raw) : [];
        return Array.isArray(parsed) ? parsed : [];
    } catch {
        return [];
    }
}

async function write(items: OutboxItem[]): Promise<void> {
    try {
        await storage.setItem(KEY, JSON.stringify(items));
    } catch {
        // If persistence fails there is nothing more we can do; surface via caller.
    }
    notify();
}

export async function enqueue(input: EnqueueInput): Promise<OutboxItem> {
    const item: OutboxItem = {
        id: generateTxnId(),
        client_txn_id: generateTxnId(),
        transaction_type: input.transaction_type,
        employee_name: input.employee_name,
        payload: input.payload,
        created_at: new Date().toISOString(),
        attempts: 0,
        ...(input.hold ? { hold: true } : {}),
    };
    const items = await read();
    items.push(item);
    await write(items);
    return item;
}

export async function getPending(): Promise<OutboxItem[]> {
    return read();
}

export async function pendingCount(): Promise<number> {
    return (await read()).length;
}

/** Delete an item the user chooses to abandon (e.g. permanently bad data). */
export async function discard(id: string): Promise<void> {
    await write((await read()).filter((i) => i.id !== id));
}

export interface FlushResult {
    sent: number;
    failed: number;
    remaining: number;
}

/**
 * Try to push every queued item to the Hub. Safe to call often and concurrently
 * (a second call while one is running is a no-op). A successful or idempotent
 * (HTTP 200) response drops the item; any error keeps it for the next pass.
 */
export async function flush(): Promise<FlushResult> {
    if (flushing) {
        return { sent: 0, failed: 0, remaining: (await read()).length };
    }
    flushing = true;
    let sent = 0;
    let failed = 0;
    try {
        const snapshot = await read();
        for (const item of snapshot) {
            try {
                await hubClient.post('/api/queue', {
                    transaction_type: item.transaction_type,
                    employee_name: item.employee_name,
                    client_txn_id: item.client_txn_id,
                    payload: item.payload,
                    ...(item.hold ? { hold: true } : {}),
                });
                await write((await read()).filter((i) => i.id !== item.id));
                sent++;
            } catch (e: any) {
                failed++;
                const items = await read();
                const idx = items.findIndex((i) => i.id === item.id);
                if (idx >= 0) {
                    items[idx].attempts += 1;
                    items[idx].last_error = String(e?.message ?? e);
                    await write(items);
                }
                // keep trying the rest; if the Hub is down they'll all fail this pass
            }
        }
    } finally {
        flushing = false;
    }
    return { sent, failed, remaining: (await read()).length };
}
