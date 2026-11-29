/**
 * Cross-platform alert.
 *
 * Why this exists
 * ---------------
 * `react-native-web` ships `Alert` as a class whose `alert()` method has an
 * EMPTY BODY:
 *
 *     class Alert { static alert() {} }
 *
 * So every `Alert.alert(...)` in this app — 39 of them, covering login errors,
 * validation messages and submit confirmations — did nothing at all on web.
 * The shop floor runs this as a PWA served by the Hub, which means a worker
 * typing the wrong PIN, or submitting an incomplete requisition, saw no
 * response whatsoever: no error, no confirmation, nothing.
 *
 * `showAlert` keeps the exact signature of `Alert.alert` so call sites swap
 * one-for-one, including button arrays and their `onPress` callbacks and the
 * `cancel` / `destructive` styles. On iOS and Android it delegates straight to
 * the real thing; on web an `AlertHost` renders it as an in-app modal.
 */
import { Alert, Platform } from 'react-native';

export type AlertButtonStyle = 'default' | 'cancel' | 'destructive';

export interface AlertButton {
    text?: string;
    onPress?: () => void;
    style?: AlertButtonStyle;
}

export interface AlertRequest {
    title: string;
    message?: string;
    buttons?: AlertButton[];
    /** Resolved by the host once a button is pressed (or the modal dismissed). */
    resolve: () => void;
}

type Listener = (request: AlertRequest) => void;

let listener: Listener | null = null;

/** Registered by <AlertHost/>. Only the web path uses it. */
export function registerAlertHost(fn: Listener | null): void {
    listener = fn;
}

/**
 * Same contract as `Alert.alert`. Returns a promise that settles when the
 * dialog closes, which the few callers that need to sequence a second dialog
 * can await; ignoring it behaves exactly like the old fire-and-forget call.
 */
export function showAlert(
    title: string,
    message?: string,
    buttons?: AlertButton[]
): Promise<void> {
    if (Platform.OS !== 'web') {
        Alert.alert(title, message, buttons as any);
        return Promise.resolve();
    }

    if (!listener) {
        // The host is mounted at the root of the app, so this only happens if
        // something fires an alert before the tree renders. Falling back to
        // the browser's own dialog is worse than useless in a PWA (it blocks
        // the tab), so log loudly instead of silently swallowing it the way
        // react-native-web did.
        console.error(`[alert] no host mounted — "${title}": ${message ?? ''}`);
        return Promise.resolve();
    }

    return new Promise<void>((resolve) => {
        listener!({ title, message, buttons, resolve });
    });
}

/** Convenience wrapper for the common two-button confirm. */
export function showConfirm(
    title: string,
    message: string,
    options: { confirmText?: string; cancelText?: string; destructive?: boolean } = {}
): Promise<boolean> {
    return new Promise<boolean>((resolve) => {
        let answer = false;
        showAlert(title, message, [
            { text: options.cancelText ?? 'Cancel', style: 'cancel', onPress: () => { answer = false; } },
            {
                text: options.confirmText ?? 'OK',
                style: options.destructive ? 'destructive' : 'default',
                onPress: () => { answer = true; },
            },
        ]).then(() => resolve(answer));
    });
}
