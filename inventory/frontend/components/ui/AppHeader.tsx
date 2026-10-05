import React from 'react';
import { View, Text, StyleSheet, TouchableOpacity, Image, Platform, StatusBar } from 'react-native';
import { useRouter } from 'expo-router';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import { getThemeColors, SPACING, BORDER_RADIUS, SHADOWS } from '../../constants/theme';
import { useTheme } from '../../contexts/ThemeContext';
import { useOutbox } from '../../contexts/OutboxContext';
import storage from '../../utils/storage';
import { showAlert } from '../../lib/alert';
import { setAuthToken } from '../../lib/api';

interface AppHeaderProps {
    showBackButton?: boolean;
    /** Page title shown in a colored strip below the uniform brand bar. */
    title?: string;
    subtitle?: string;
    /** MaterialCommunityIcons name for the small tile beside the title. */
    icon?: string;
    /** Ties the title strip to a transaction type's color (e.g. TRANSACTION_COLORS.mto). */
    accentColor?: string;
    /** Show the theme toggle + logout controls. Reserved for the homepage only. */
    showActions?: boolean;
}

/**
 * The single top bar used on every screen. Row 1 (logo, and — home screen
 * only — theme/logout) is always the same everywhere. Row 2 is an optional
 * per-page title strip that sits *below* the uniform bar rather than
 * replacing it.
 */
export default function AppHeader({ showBackButton = false, title, subtitle, icon, accentColor, showActions = false }: AppHeaderProps) {
    const router = useRouter();
    const { isDark, toggleTheme } = useTheme();
    const colors = getThemeColors(isDark);
    const { pendingCount, flushNow } = useOutbox();
    const tint = accentColor || colors.accent;

    const doLogout = async () => {
        await storage.removeItem('user');
        // Drop the worker session too. Clearing only 'user' left a valid
        // bearer token in storage, which the next person to pick up the shared
        // tablet would have carried into their own requests.
        await setAuthToken(null);
        router.replace('/auth/login' as any);
    };

    const handleLogout = () => {
        // `showAlert` handles the web case (react-native-web's Alert.alert is
        // an empty function), so this no longer needs the window.confirm
        // workaround that used to live here — that blocked the whole tab and
        // looked nothing like the rest of the app.
        showAlert(
            'Logout',
            'Are you sure you want to logout?',
            [
                { text: 'Cancel', style: 'cancel' },
                { text: 'Logout', style: 'destructive', onPress: doLogout },
            ]
        );
    };

    return (
        <View>
            <View style={[styles.header, { backgroundColor: colors.card }]}>
                <View style={styles.leftGroup}>
                    {showBackButton && (
                        <TouchableOpacity onPress={() => router.back()} style={[styles.iconBtn, { backgroundColor: colors.cardSecondary }]}>
                            <MaterialCommunityIcons name="arrow-left" size={22} color={colors.textPrimary} />
                        </TouchableOpacity>
                    )}
                    <Image
                        source={require('../../assets/images/logo.png')}
                        style={styles.logo}
                        resizeMode="contain"
                    />
                </View>

                <View style={styles.rightGroup}>
                    {pendingCount > 0 && (
                        <TouchableOpacity
                            style={[styles.pendingPill, { backgroundColor: colors.warning + '18' }]}
                            onPress={() => flushNow()}
                            accessibilityLabel={`${pendingCount} transactions waiting to sync. Tap to retry now.`}
                        >
                            <MaterialCommunityIcons name="cloud-upload-outline" size={15} color={colors.warning} />
                            <Text style={[styles.pendingText, { color: colors.warning }]}>{pendingCount}</Text>
                        </TouchableOpacity>
                    )}
                    {showActions && (
                        <>
                            <TouchableOpacity
                                style={[styles.iconBtn, { backgroundColor: colors.cardSecondary }]}
                                onPress={toggleTheme}
                            >
                                <MaterialCommunityIcons
                                    name={isDark ? "weather-sunny" : "moon-waning-crescent"}
                                    size={20}
                                    color={colors.accent}
                                />
                            </TouchableOpacity>
                            <TouchableOpacity
                                style={[styles.iconBtn, { backgroundColor: colors.cardSecondary }]}
                                onPress={handleLogout}
                            >
                                <MaterialCommunityIcons name="logout" size={20} color={colors.danger} />
                            </TouchableOpacity>
                        </>
                    )}
                </View>
            </View>

            {title && (
                <View style={[styles.titleStrip, { backgroundColor: colors.card, borderTopColor: colors.background, borderLeftWidth: 4, borderLeftColor: tint }]}>
                    {icon && (
                        <View style={[styles.titleIcon, { backgroundColor: tint + '18' }]}>
                            <MaterialCommunityIcons name={icon as any} size={18} color={tint} />
                        </View>
                    )}
                    <View style={styles.titleTextCol}>
                        <Text style={[styles.titleText, { color: colors.textPrimary }]} numberOfLines={1}>{title}</Text>
                        {subtitle && (
                            <Text style={[styles.subtitleText, { color: colors.textSecondary }]} numberOfLines={1}>{subtitle}</Text>
                        )}
                    </View>
                </View>
            )}
        </View>
    );
}

const styles = StyleSheet.create({
    header: {
        flexDirection: 'row',
        alignItems: 'center',
        justifyContent: 'space-between',
        paddingHorizontal: SPACING.md,
        paddingVertical: SPACING.sm,
        paddingTop: Platform.OS === 'android' ? (StatusBar.currentHeight ?? 24) + SPACING.sm : SPACING.sm,
        // A soft shadow instead of a hairline border reads as an elevated,
        // modern app bar rather than a flat bordered strip.
        ...SHADOWS.sm,
        zIndex: 10,
    },
    leftGroup: {
        flexDirection: 'row',
        alignItems: 'center',
        gap: SPACING.sm,
        flex: 1,
    },
    iconBtn: {
        width: 38,
        height: 38,
        borderRadius: BORDER_RADIUS.md,
        alignItems: 'center',
        justifyContent: 'center',
    },
    logo: {
        width: 150,
        height: 52,
    },
    rightGroup: {
        flexDirection: 'row',
        alignItems: 'center',
        gap: SPACING.sm,
    },
    pendingPill: {
        flexDirection: 'row',
        alignItems: 'center',
        gap: 4,
        paddingHorizontal: 9,
        height: 38,
        borderRadius: BORDER_RADIUS.md,
    },
    pendingText: {
        fontSize: 13,
        fontWeight: '700',
    },
    titleStrip: {
        flexDirection: 'row',
        alignItems: 'center',
        gap: SPACING.sm,
        paddingHorizontal: SPACING.md,
        paddingVertical: SPACING.sm,
        borderTopWidth: 1,
    },
    titleIcon: {
        width: 34,
        height: 34,
        borderRadius: BORDER_RADIUS.sm,
        alignItems: 'center',
        justifyContent: 'center',
    },
    titleTextCol: {
        flex: 1,
    },
    titleText: {
        fontSize: 16,
        fontWeight: '700',
        letterSpacing: -0.2,
    },
    subtitleText: {
        fontSize: 12,
        marginTop: 1,
    },
});
