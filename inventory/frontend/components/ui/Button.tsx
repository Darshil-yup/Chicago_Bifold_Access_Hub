import React from 'react';
import { TouchableOpacity, Text, StyleSheet, ActivityIndicator, ViewStyle, TextStyle } from 'react-native';
import { getThemeColors, BORDER_RADIUS, SPACING } from '../../constants/theme';
import { useTheme } from '../../contexts/ThemeContext';

interface ButtonProps {
    title: string;
    onPress: () => void;
    variant?: 'primary' | 'secondary' | 'danger' | 'outline';
    loading?: boolean;
    disabled?: boolean;
    style?: ViewStyle;
    textStyle?: TextStyle;
    icon?: React.ReactNode;
}

export default function Button({
    title,
    onPress,
    variant = 'primary',
    loading = false,
    disabled = false,
    style,
    textStyle,
    icon,
}: ButtonProps) {
    const { isDark } = useTheme();
    const colors = getThemeColors(isDark);

    const getBackgroundColor = () => {
        if (disabled) return colors.textSecondary;
        switch (variant) {
            case 'primary': return colors.accent;
            case 'secondary': return colors.primaryLight;
            case 'danger': return colors.danger;
            case 'outline': return 'transparent';
            default: return colors.accent;
        }
    };

    const getTextColor = () => {
        if (variant === 'outline') return isDark ? colors.textPrimary : colors.primary;
        // Primary is now a navy button (Hub-matched), so its label + icon must be
        // white for contrast — the old code used the (dark) brand color here,
        // which became invisible once the button background turned navy too.
        if (variant === 'primary') return colors.textInverse;
        return colors.textInverse;
    };

    const getBorderColor = () => {
        if (variant === 'outline') return isDark ? colors.border : colors.primary;
        return 'transparent';
    };

    return (
        <TouchableOpacity
            style={[
                styles.button,
                {
                    backgroundColor: getBackgroundColor(),
                    borderColor: getBorderColor(),
                    borderWidth: variant === 'outline' ? 1 : 0,
                },
                style,
            ]}
            onPress={onPress}
            disabled={disabled || loading}
            activeOpacity={0.8}
        >
            {loading ? (
                <ActivityIndicator color={getTextColor()} />
            ) : (
                <>
                    {/* Force the icon to the same colour as the label so a
                        passed-in icon (screens hand us one tinted with the old
                        brand colour) always contrasts against the button. */}
                    {React.isValidElement(icon)
                        ? React.cloneElement(icon as React.ReactElement<any>, { color: getTextColor() })
                        : icon}
                    <Text
                        style={[
                            styles.text,
                            {
                                color: getTextColor(),
                                marginLeft: icon ? 8 : 0,
                            },
                            textStyle,
                        ]}
                    >
                        {title}
                    </Text>
                </>
            )}
        </TouchableOpacity>
    );
}

const styles = StyleSheet.create({
    button: {
        flexDirection: 'row',
        alignItems: 'center',
        justifyContent: 'center',
        paddingVertical: SPACING.md,
        paddingHorizontal: SPACING.lg,
        borderRadius: BORDER_RADIUS.md,
        minHeight: 50,
    },
    text: {
        fontSize: 16,
        fontWeight: '600',
    },
});
