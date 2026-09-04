import React from 'react';
import { View, Text, StyleSheet } from 'react-native';
import { getThemeColors, SPACING, BORDER_RADIUS } from '../../constants/theme';
import { useTheme } from '../../contexts/ThemeContext';
import Card from './Card';

interface EmployeeBadgeProps {
    name?: string;
    accentColor: string;
}

function initialsOf(name?: string): string {
    if (!name) return '?';
    return name
        .trim()
        .split(/\s+/)
        .map((w) => w[0])
        .slice(0, 2)
        .join('')
        .toUpperCase();
}

/**
 * Compact "who's working on this" strip shown at the top of each transaction
 * screen — replaces the old pair of square tiles (one of which just repeated
 * the screen title, already shown in AppHeader).
 */
export default function EmployeeBadge({ name, accentColor }: EmployeeBadgeProps) {
    const { isDark } = useTheme();
    const colors = getThemeColors(isDark);
    const today = new Date().toLocaleDateString(undefined, {
        weekday: 'short',
        month: 'short',
        day: 'numeric',
    });

    return (
        <Card noPadding style={styles.card}>
            <View style={styles.row}>
                <View style={[styles.avatar, { backgroundColor: accentColor + '1A' }]}>
                    <Text style={[styles.avatarText, { color: accentColor }]}>{initialsOf(name)}</Text>
                </View>
                <View style={styles.textCol}>
                    <Text style={[styles.name, { color: colors.textPrimary }]} numberOfLines={1}>
                        {name || 'Unknown employee'}
                    </Text>
                    <Text style={[styles.date, { color: colors.textSecondary }]}>{today}</Text>
                </View>
            </View>
        </Card>
    );
}

const styles = StyleSheet.create({
    card: {
        marginBottom: SPACING.md,
    },
    row: {
        flexDirection: 'row',
        alignItems: 'center',
        gap: SPACING.md,
        padding: SPACING.md,
    },
    avatar: {
        width: 44,
        height: 44,
        borderRadius: BORDER_RADIUS.md,
        alignItems: 'center',
        justifyContent: 'center',
    },
    avatarText: {
        fontSize: 15,
        fontWeight: '700',
    },
    textCol: {
        flex: 1,
    },
    name: {
        fontSize: 15,
        fontWeight: '700',
    },
    date: {
        fontSize: 12,
        marginTop: 1,
    },
});
