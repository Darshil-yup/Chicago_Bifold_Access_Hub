import React from 'react';
import { View, Text, StyleSheet, TouchableOpacity, Image, Platform, StatusBar } from 'react-native';
import { useRouter } from 'expo-router';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import { getThemeColors, SPACING, BORDER_RADIUS } from '../../constants/theme';
import { useTheme } from '../../contexts/ThemeContext';
import { useOutbox } from '../../contexts/OutboxContext';

interface AppHeaderProps {
    showBackButton?: boolean;
}

export default function AppHeader({ showBackButton = false }: AppHeaderProps) {
    const router = useRouter();
    const { isDark, toggleTheme } = useTheme();
    const colors = getThemeColors(isDark);
    const { pendingCount, flushNow } = useOutbox();

    return (
        <View style={[styles.header, { borderBottomColor: colors.border }]}>
            {showBackButton ? (
                <TouchableOpacity onPress={() => router.back()} style={[styles.backButton, { backgroundColor: colors.primary + '20' }]}>
                    <MaterialCommunityIcons name="arrow-left" size={24} color={colors.accent} />
                </TouchableOpacity>
            ) : (
                <View style={styles.placeholder} />
            )}

            <Image
                source={require('../../assets/images/logo.png')}
                style={styles.logo}
                resizeMode="contain"
            />

            <View style={styles.rightGroup}>
                {pendingCount > 0 && (
                    <TouchableOpacity
                        style={[styles.pendingPill, { backgroundColor: colors.accent + '20' }]}
                        onPress={() => flushNow()}
                        accessibilityLabel={`${pendingCount} transactions waiting to sync. Tap to retry now.`}
                    >
                        <MaterialCommunityIcons name="cloud-upload-outline" size={16} color={colors.accent} />
                        <Text style={[styles.pendingText, { color: colors.accent }]}>{pendingCount}</Text>
                    </TouchableOpacity>
                )}
                <TouchableOpacity
                    style={[styles.themeButton, { backgroundColor: colors.accent + '20' }]}
                    onPress={toggleTheme}
                >
                    <MaterialCommunityIcons
                        name={isDark ? "weather-sunny" : "moon-waning-crescent"}
                        size={22}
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
        paddingVertical: SPACING.md,
        paddingTop: Platform.OS === 'android' ? (StatusBar.currentHeight ?? 24) + SPACING.sm : SPACING.md,
        borderBottomWidth: 1,
    },
    backButton: {
        padding: SPACING.sm,
        borderRadius: BORDER_RADIUS.md,
    },
    placeholder: {
        width: 40,
    },
    logo: {
        width: 150,
        height: 60,
    },
    themeButton: {
        padding: 8,
        borderRadius: BORDER_RADIUS.md,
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
        paddingHorizontal: 8,
        paddingVertical: 6,
        borderRadius: BORDER_RADIUS.md,
    },
    pendingText: {
        fontSize: 13,
        fontWeight: '700',
    },
});
