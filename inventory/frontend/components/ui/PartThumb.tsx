import React, { useEffect, useState } from 'react';
import { View, Image, StyleSheet } from 'react-native';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import { getThemeColors, BORDER_RADIUS } from '../../constants/theme';
import { useTheme } from '../../contexts/ThemeContext';
import { partImageUrl } from '../../lib/api';

interface PartLike {
    cbf_part_no: string;
    has_image?: boolean;
}

interface PartThumbProps {
    part?: PartLike;
    size?: number;
}

/**
 * A part's photo, or a neutral placeholder tile when it has none — used
 * everywhere a part is shown (selectors, entry lists) so the layout never
 * jumps between parts that do and don't have a picture. A picture that cannot
 * be loaded (the file moved, the share is unreachable) falls back to the same
 * tile instead of leaving a blank box.
 */
export default function PartThumb({ part, size = 44 }: PartThumbProps) {
    const { isDark } = useTheme();
    const colors = getThemeColors(isDark);
    const box = { width: size, height: size, borderRadius: BORDER_RADIUS.sm };
    const [failed, setFailed] = useState(false);

    // A different part gets a fresh try.
    useEffect(() => { setFailed(false); }, [part?.cbf_part_no]);

    if (part?.has_image && !failed) {
        return (
            <Image
                source={{ uri: partImageUrl(part.cbf_part_no) }}
                style={[box, { backgroundColor: colors.cardSecondary }]}
                resizeMode="cover"
                onError={() => setFailed(true)}
            />
        );
    }
    return (
        <View style={[box, styles.placeholder, { backgroundColor: colors.cardSecondary }]}>
            <MaterialCommunityIcons name="image-off-outline" size={size * 0.4} color={colors.textLight} />
        </View>
    );
}

const styles = StyleSheet.create({
    placeholder: {
        alignItems: 'center',
        justifyContent: 'center',
    },
});
