/**
 * Renders `showAlert()` calls as an in-app modal on web.
 *
 * Mounted once at the root of the app (app/_layout.tsx). On iOS and Android
 * `showAlert` delegates to the native `Alert` and this host never fires, so
 * the modal below is the web experience only — see lib/alert.ts for why web
 * needs one at all.
 *
 * Styled to the Access Hub's dialog language: white card, 14px radius, navy
 * primary button, garnet destructive, and the same status colours the Hub
 * console uses for its banners.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
    Animated,
    Easing,
    Modal,
    Platform,
    Pressable,
    StyleSheet,
    Text,
    View,
} from 'react-native';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import {
    AlertButton,
    AlertRequest,
    registerAlertHost,
} from '../../lib/alert';
import { getThemeColors, SPACING, BORDER_RADIUS, SHADOWS } from '../../constants/theme';
import { useTheme } from '../../contexts/ThemeContext';

const DEFAULT_BUTTON: AlertButton = { text: 'OK', style: 'default' };

/**
 * Titles are the only signal the old `Alert.alert` calls carried about what
 * kind of message this is, so they pick the icon and accent. Anything that
 * does not match reads as informational.
 */
function toneFor(title: string): 'error' | 'success' | 'warning' | 'info' {
    const t = title.toLowerCase();
    if (/(error|failed|invalid|incorrect|unable|cannot|denied|unreachable)/.test(t)) return 'error';
    if (/(success|saved|submitted|complete|recorded|updated|done)/.test(t)) return 'success';
    if (/(warning|attention|confirm|are you sure|discard|remove|delete|too many)/.test(t)) return 'warning';
    return 'info';
}

export default function AlertHost() {
    const { isDark } = useTheme();
    const colors = getThemeColors(isDark);
    const [request, setRequest] = useState<AlertRequest | null>(null);

    // Requests that arrive while one is already showing wait their turn rather
    // than clobbering it — a submit handler that reports two problems in a row
    // used to lose the first one.
    const queue = useRef<AlertRequest[]>([]);
    const fade = useRef(new Animated.Value(0)).current;
    const scale = useRef(new Animated.Value(0.92)).current;

    useEffect(() => {
        registerAlertHost((next) => {
            setRequest((current) => {
                if (current) {
                    queue.current.push(next);
                    return current;
                }
                return next;
            });
        });
        return () => registerAlertHost(null);
    }, []);

    useEffect(() => {
        if (!request) return;
        fade.setValue(0);
        scale.setValue(0.92);
        Animated.parallel([
            Animated.timing(fade, {
                toValue: 1, duration: 160, easing: Easing.out(Easing.quad),
                useNativeDriver: Platform.OS !== 'web',
            }),
            Animated.timing(scale, {
                toValue: 1, duration: 180, easing: Easing.out(Easing.cubic),
                useNativeDriver: Platform.OS !== 'web',
            }),
        ]).start();
    }, [request]);

    const dismiss = useCallback((button?: AlertButton) => {
        const active = request;
        setRequest(null);
        if (active) {
            // Fire the caller's callback BEFORE resolving, so an awaited
            // showAlert() sees the side effects of the button it reports.
            try { button?.onPress?.(); } catch (e) { console.error('[alert] onPress threw', e); }
            active.resolve();
        }
        const next = queue.current.shift();
        if (next) setTimeout(() => setRequest(next), 120);
    }, [request]);

    if (!request) return null;

    const buttons = request.buttons?.length ? request.buttons : [DEFAULT_BUTTON];
    const tone = toneFor(request.title);
    const accent = {
        error: colors.danger,
        success: colors.success,
        warning: colors.warning,
        info: colors.accent,
    }[tone];
    const icon = {
        error: 'alert-circle',
        success: 'check-circle',
        warning: 'alert',
        info: 'information',
    }[tone] as any;

    return (
        <Modal transparent animationType="none" visible onRequestClose={() => dismiss()}>
            <Animated.View style={[styles.backdrop, { opacity: fade }]}>
                {/* Tapping the scrim dismisses, matching the native Alert's
                    behaviour for a single-button dialog. A dialog with a
                    cancel button reports that button instead, so a stray tap
                    can never be read as a confirmation. */}
                <Pressable
                    style={StyleSheet.absoluteFill}
                    accessibilityLabel="Dismiss"
                    onPress={() => dismiss(buttons.find((b) => b.style === 'cancel'))}
                />
                <Animated.View
                    style={[
                        styles.card,
                        { backgroundColor: colors.card, transform: [{ scale }] },
                        SHADOWS.lg,
                    ]}
                >
                    <View style={[styles.iconWrap, { backgroundColor: accent + '18' }]}>
                        <MaterialCommunityIcons name={icon} size={26} color={accent} />
                    </View>

                    <Text style={[styles.title, { color: colors.textPrimary }]}>
                        {request.title}
                    </Text>
                    {!!request.message && (
                        <Text style={[styles.message, { color: colors.textSecondary }]}>
                            {request.message}
                        </Text>
                    )}

                    <View style={[styles.actions, buttons.length > 2 && styles.actionsStacked]}>
                        {buttons.map((button, i) => {
                            const isCancel = button.style === 'cancel';
                            const isDestructive = button.style === 'destructive';
                            return (
                                <Pressable
                                    key={`${button.text ?? i}-${i}`}
                                    onPress={() => dismiss(button)}
                                    accessibilityRole="button"
                                    style={({ pressed }) => [
                                        styles.button,
                                        buttons.length > 2 && styles.buttonStacked,
                                        isCancel
                                            ? { backgroundColor: colors.cardSecondary, borderColor: colors.border }
                                            : { backgroundColor: isDestructive ? colors.danger : colors.primary,
                                                borderColor: isDestructive ? colors.danger : colors.primary },
                                        pressed && { opacity: 0.85 },
                                    ]}
                                >
                                    <Text
                                        style={[
                                            styles.buttonText,
                                            { color: isCancel ? colors.textSecondary : '#FFFFFF' },
                                        ]}
                                    >
                                        {button.text ?? 'OK'}
                                    </Text>
                                </Pressable>
                            );
                        })}
                    </View>
                </Animated.View>
            </Animated.View>
        </Modal>
    );
}

const styles = StyleSheet.create({
    backdrop: {
        flex: 1,
        backgroundColor: 'rgba(0,20,40,0.45)',
        alignItems: 'center',
        justifyContent: 'center',
        padding: SPACING.lg,
    },
    card: {
        width: '100%',
        maxWidth: 380,
        borderRadius: BORDER_RADIUS.lg,
        padding: SPACING.xl,
        alignItems: 'center',
    },
    iconWrap: {
        width: 52,
        height: 52,
        borderRadius: BORDER_RADIUS.circle,
        alignItems: 'center',
        justifyContent: 'center',
        marginBottom: SPACING.md,
    },
    title: {
        fontSize: 17,
        fontWeight: '700',
        letterSpacing: -0.2,
        textAlign: 'center',
    },
    message: {
        fontSize: 14,
        lineHeight: 20,
        textAlign: 'center',
        marginTop: SPACING.xs,
    },
    actions: {
        flexDirection: 'row',
        gap: SPACING.sm,
        marginTop: SPACING.lg,
        alignSelf: 'stretch',
    },
    actionsStacked: { flexDirection: 'column' },
    button: {
        flex: 1,
        paddingVertical: 11,
        paddingHorizontal: SPACING.md,
        borderRadius: BORDER_RADIUS.md,
        borderWidth: 1,
        alignItems: 'center',
        justifyContent: 'center',
    },
    buttonStacked: { flex: 0 },
    buttonText: { fontSize: 15, fontWeight: '600' },
});
