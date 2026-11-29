import React from 'react';
import { View, StyleSheet, ViewStyle } from 'react-native';
import { getThemeColors, BORDER_RADIUS, SHADOWS, SPACING } from '../../constants/theme';
import { useTheme } from '../../contexts/ThemeContext';

interface CardProps {
    children: React.ReactNode;
    style?: ViewStyle;
    noPadding?: boolean;
}

export default function Card({ children, style, noPadding = false }: CardProps) {
    const { isDark } = useTheme();
    const colors = getThemeColors(isDark);

    return (
        <View
            style={[
                styles.card,
                { backgroundColor: colors.card },
                noPadding ? { padding: 0 } : { padding: SPACING.md },
                style,
            ]}
        >
            {children}
        </View>
    );
}

const styles = StyleSheet.create({
    card: {
        // Borderless + soft shadow reads as a modern "floating" surface rather
        // than a bordered box — definition comes from the card/background
        // color difference plus the shadow, not a hairline.
        borderRadius: BORDER_RADIUS.lg,
        ...SHADOWS.md,
        marginBottom: SPACING.md,
    },
});
