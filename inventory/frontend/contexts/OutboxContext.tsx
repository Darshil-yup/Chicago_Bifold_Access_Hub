import React, {
    createContext,
    useContext,
    useEffect,
    useState,
    useCallback,
    ReactNode,
} from 'react';
import { AppState } from 'react-native';
import * as outbox from '../lib/outbox';
import type { EnqueueInput, OutboxItem } from '../lib/outbox';

interface OutboxContextType {
    /** Number of transactions queued on the device and not yet accepted by the Hub. */
    pendingCount: number;
    /** Durably queue a transaction, then kick off a background flush. Always resolves. */
    enqueue: (input: EnqueueInput) => Promise<OutboxItem>;
    /** Force an immediate sync attempt. */
    flushNow: () => Promise<void>;
}

const OutboxContext = createContext<OutboxContextType | undefined>(undefined);

const FLUSH_INTERVAL_MS = 20_000;

export function OutboxProvider({ children }: { children: ReactNode }) {
    const [pendingCount, setPendingCount] = useState(0);

    const refresh = useCallback(async () => {
        setPendingCount(await outbox.pendingCount());
    }, []);

    useEffect(() => {
        let cancelled = false;
        const tick = async () => {
            await outbox.flush();
            if (!cancelled) await refresh();
        };

        refresh();
        const unsub = outbox.subscribe(refresh);
        tick(); // attempt on mount
        const interval = setInterval(tick, FLUSH_INTERVAL_MS);
        const appStateSub = AppState.addEventListener('change', (s) => {
            if (s === 'active') tick();
        });

        return () => {
            cancelled = true;
            unsub();
            clearInterval(interval);
            appStateSub.remove();
        };
    }, [refresh]);

    const enqueue = useCallback(
        async (input: EnqueueInput) => {
            const item = await outbox.enqueue(input);
            outbox.flush().then(refresh); // fire-and-forget
            return item;
        },
        [refresh],
    );

    const flushNow = useCallback(async () => {
        await outbox.flush();
        await refresh();
    }, [refresh]);

    return (
        <OutboxContext.Provider value={{ pendingCount, enqueue, flushNow }}>
            {children}
        </OutboxContext.Provider>
    );
}

export function useOutbox(): OutboxContextType {
    const ctx = useContext(OutboxContext);
    if (!ctx) {
        throw new Error('useOutbox must be used within an OutboxProvider');
    }
    return ctx;
}
