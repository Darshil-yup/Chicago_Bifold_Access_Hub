import React from 'react';
import { View, Text, StyleSheet, TouchableOpacity, Image, Platform, StatusBar } from 'react-native';
import { useRouter } from 'expo-router';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import { getThemeColors, SPACING, BORDER_RADIUS, SHADOWS } from '../../constants/theme';
import { useTheme } from '../../contexts/ThemeContext';
import { useOutbox } from '../../contexts/OutboxContext';

interface AppHeaderProps {
    showBackButton?: boolean;
    /** Page title shown next to the back button. Omit to show the full logo (home screen use). */
    title?: string;
    subtitle?: string;
    /** MaterialCommunityIcons name for the small tile beside the title. */
    icon?: string;
    /** Ties the header to a transaction type's color (e.g. TRANSACTION_COLORS.mto). */
    accentColor?: string;
}

export default function AppHeader({ showBackButton = false, title, subtitle, icon, accentColor }: AppHeaderProps) {
    const router = useRouter();
    const { isDark, toggleTheme } = useTheme();
    const colors = getThemeColors(isDark);
    const { pendingCount, flushNow } = useOutbox();
    const tint = accentColor || colors.accent;

    return (
        <View style={[styles.header, { backgroundColor: colors.card }]}>
            <View style={styles.leftGroup}>
                {showBackButton && (
                    <TouchableOpacity onPress={() => router.back()} style={[styles.backButton, { backgroundColor: colors.cardSecondary }]}>
                        <MaterialCommunityIcons name="arrow-left" size={22} color={colors.textPrimary} />
                    </TouchableOpacity>
                )}

                {title ? (
                    <View style={styles.titleRow}>
                        {icon && (
                            <View style={[styles.titleIcon, { backgroundColor: tint + '18' }]}>
                                <MaterialCommunityIcons name={icon as any} size={18} color={tint} />
                            </View>
                        )}
                        <View>
                            <Text style={[styles.titleText, { color: colors.textPrimary }]} numberOfLines={1}>{title}</Text>
                            {subtitle && (
                                <Text style={[styles.subtitleText, { color: colors.textSecondary }]} numberOfLines={1}>{subtitle}</Text>
                            )}
                        </View>
                    </View>
                ) : (
                    <Image
                        source={require('../../assets/images/logo.png')}
                        style={styles.logo}
                        resizeMode="contain"
                    />
                )}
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
                <TouchableOpacity
                    style={[styles.themeButton, { backgroundColor: colors.cardSecondary }]}
                    onPress={toggleTheme}
                >
                    <MaterialCommunityIcons
                        name={isDark ? "weather-sunny" : "moon-waning-crescent"}
                        size={20}
                        color={colors.accent}
                    />
                </TouchableOpacity>
            </View>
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
    backButton: {
        width: 38,
        height: 38,
        borderRadius: BORDER_RADIUS.md,
        alignItems: 'center',
        justifyContent: 'center',
    },
    titleRow: {
        flexDirection: 'row',
        alignItems: 'center',
        gap: SPACING.sm,
        flex: 1,
    },
    titleIcon: {
        width: 34,
        height: 34,
        borderRadius: BORDER_RADIUS.sm,
        alignItems: 'center',
        justifyContent: 'center',
    },
    titleText: {
        fontSize: 17,
        fontWeight: '700',
        letterSpacing: -0.2,
    },
    subtitleText: {
        fontSize: 12,
        marginTop: 1,
    },
    logo: {
        width: 150,
        height: 60,
    },
    themeButton: {
        width: 38,
        height: 38,
        borderRadius: BORDER_RADIUS.md,
        alignItems: 'center',
        justifyContent: 'center',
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
});
