import { useEffect, useRef } from 'react';
import { AppState, Platform } from 'react-native';

/**
 * Keep a screen's data current without reloading it.
 *
 * Runs `refresh` every `ms` milliseconds, and once more the moment the app or browser tab comes back to the front. It stays
 * quiet while the app is in the background, and while `paused` is true (the person is typing or editing), so a refresh can
 * never wipe out something half-entered. A refresh that fails is simply tried again next time.
 */
export default function useAutoRefresh(refresh: () => void | Promise<void>, ms = 20000, paused = false) {
    const latest = useRef(refresh);
    latest.current = refresh;
    const hold = useRef(paused);
    hold.current = paused;

    useEffect(() => {
        let running = false;
        const run = async () => {
            if (running || hold.current) return;
            if (Platform.OS === 'web' && typeof document !== 'undefined' && document.hidden) return;
            if (AppState.currentState && AppState.currentState !== 'active') return;
            running = true;
            try { await latest.current(); } catch { /* try again next time */ } finally { running = false; }
        };
        const timer = setInterval(run, ms);
        const sub = AppState.addEventListener('change', (s) => { if (s === 'active') setTimeout(run, 400); });
        const onVisible = () => { if (typeof document !== 'undefined' && !document.hidden) setTimeout(run, 400); };
        if (Platform.OS === 'web' && typeof document !== 'undefined') document.addEventListener('visibilitychange', onVisible);
        return () => {
            clearInterval(timer);
            sub.remove();
            if (Platform.OS === 'web' && typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVisible);
        };
    }, [ms]);
}
