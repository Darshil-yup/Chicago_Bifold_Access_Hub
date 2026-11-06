import React, { useEffect, useRef } from 'react';
import { View, Text, ScrollView, TouchableOpacity, StyleSheet } from 'react-native';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import { getThemeColors, SPACING, BORDER_RADIUS } from '../constants/theme';
import { useTheme } from '../contexts/ThemeContext';
import { stepRack, swipeDirection } from '../utils/rackGroups';

export const ALL_RACKS = 'ALL';
const CHIP_WIDTH = 92;

interface RackTabsProps {
    racks: { rack: string; count: number }[];
    total: number;
    active: string;                       // ALL_RACKS or a rack name
    onChange: (rack: string) => void;
    children: React.ReactNode;            // the lines of the active rack: swiping them left / right moves to the next / previous rack
}

/** Where a finger is. On a phone the event has the point itself; in a browser it is inside touches / changedTouches. */
function touchPoint(ev: any): { x: number; y: number } | null {
    const t = (ev?.changedTouches && ev.changedTouches[0]) || (ev?.touches && ev.touches[0]) || ev;
    const x = t?.pageX ?? t?.clientX;
    const y = t?.pageY ?? t?.clientY;
    return typeof x === 'number' && typeof y === 'number' ? { x, y } : null;
}

/**
 * A long count day read one rack at a time: a bar of rack chips (tap one, or use the arrows), and the lines below it can be
 * swiped left or right to move to the next or previous rack.
 */
export default function RackTabs({ racks, total, active, onChange, children }: RackTabsProps) {
    const { isDark } = useTheme();
    const colors = getThemeColors(isDark);
    const scroller = useRef<ScrollView>(null);
    const touch = useRef<{ x: number; y: number } | null>(null);
    const names = racks.map((r) => r.rack);

    useEffect(() => {
        const at = Math.max(0, ['ALL', ...names].indexOf(active));
        scroller.current?.scrollTo({ x: Math.max(0, at * CHIP_WIDTH - CHIP_WIDTH), animated: true });
    }, [active, names.join('|')]);

    const go = (step: 1 | -1) => onChange(stepRack(names, active, step));
    const activeCount = active === ALL_RACKS ? total : racks.find((r) => r.rack === active)?.count ?? 0;

    const chip = (key: string, label: string, count: number) => {
        const on = active === key;
        return (
            <TouchableOpacity
                key={key}
                onPress={() => onChange(key)}
                style={[styles.chip, { width: CHIP_WIDTH - 8, borderColor: on ? colors.accent : colors.border, backgroundColor: on ? colors.accent : colors.card }]}
                accessibilityRole="button"
                accessibilityState={{ selected: on }}
            >
                <Text style={[styles.chipLabel, { color: on ? '#fff' : colors.textPrimary }]} numberOfLines={1}>{label}</Text>
                <Text style={[styles.chipCount, { color: on ? '#fff' : colors.textSecondary }]}>{count}</Text>
            </TouchableOpacity>
        );
    };

    return (
        <View>
            <View style={styles.barRow}>
                <TouchableOpacity onPress={() => go(-1)} style={styles.arrow} accessibilityLabel="Previous rack" disabled={active === ALL_RACKS}>
                    <MaterialCommunityIcons name="chevron-left" size={26} color={active === ALL_RACKS ? colors.textLight : colors.accent} />
                </TouchableOpacity>
                <ScrollView ref={scroller} horizontal showsHorizontalScrollIndicator={false} style={{ flex: 1 }} contentContainerStyle={{ paddingVertical: 4 }}>
                    {chip(ALL_RACKS, 'All racks', total)}
                    {racks.map((r) => chip(r.rack, r.rack, r.count))}
                </ScrollView>
                <TouchableOpacity onPress={() => go(1)} style={styles.arrow} accessibilityLabel="Next rack" disabled={active === names[names.length - 1]}>
                    <MaterialCommunityIcons name="chevron-right" size={26} color={active === names[names.length - 1] ? colors.textLight : colors.accent} />
                </TouchableOpacity>
            </View>
            <Text style={[styles.caption, { color: colors.textSecondary }]}>
                {active === ALL_RACKS ? `All ${racks.length} racks · ${total} lines` : `Rack ${active} · ${activeCount} line${activeCount === 1 ? '' : 's'}`}
                {racks.length > 1 ? '  ·  swipe left or right for the next rack' : ''}
            </Text>
            <View
                onTouchStart={(e) => { touch.current = touchPoint(e.nativeEvent); }}
                onTouchEnd={(e) => {
                    const start = touch.current;
                    touch.current = null;
                    const end = touchPoint(e.nativeEvent);
                    if (!start || !end) return;
                    const dir = swipeDirection(end.x - start.x, end.y - start.y);
                    if (dir === 'next') go(1);
                    else if (dir === 'prev') go(-1);
                }}
            >
                {children}
            </View>
        </View>
    );
}

const styles = StyleSheet.create({
    barRow: { flexDirection: 'row', alignItems: 'center' },
    arrow: { paddingHorizontal: 2, paddingVertical: 6 },
    chip: { marginRight: 8, paddingVertical: 6, paddingHorizontal: 8, borderRadius: BORDER_RADIUS.md, borderWidth: 1, alignItems: 'center' },
    chipLabel: { fontSize: 13, fontWeight: '700' },
    chipCount: { fontSize: 11, fontWeight: '600', marginTop: 1 },
    caption: { fontSize: 12, fontWeight: '500', marginTop: SPACING.xs, marginBottom: SPACING.sm },
});
