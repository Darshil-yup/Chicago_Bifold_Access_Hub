import React, { useState, useEffect } from 'react';
import {
    View,
    Text,
    StyleSheet,
    TouchableOpacity,
    SafeAreaView,
    Alert,
    Image,
    Platform,
    StatusBar,
} from 'react-native';
import { useRouter } from 'expo-router';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import storage from '../../utils/storage';
import apiClient from '../../lib/api';
import { getThemeColors, SPACING, BORDER_RADIUS, SHADOWS, TRANSACTION_COLORS } from '../../constants/theme';
import { useTheme } from '../../contexts/ThemeContext';

function greeting(): string {
    const h = new Date().getHours();
    if (h < 12) return 'Good morning';
    if (h < 17) return 'Good afternoon';
    return 'Good evening';
}

export default function HomeScreen() {
    const router = useRouter();
    const { isDark, toggleTheme } = useTheme();
    const colors = getThemeColors(isDark);
    const [userName, setUserName] = useState('');
    const [todayCounts, setTodayCounts] = useState<Record<string, number>>({});

    useEffect(() => {
        loadUser();
        loadTodayCounts();
    }, []);

    const loadUser = async () => {
        try {
            const userData = await storage.getItem('user');
            if (userData) {
                const user = JSON.parse(userData);
                setUserName(user.name);
            }
        } catch (error) {
            console.error('Error loading user:', error);
        }
    };

    const loadTodayCounts = async () => {
        try {
            const [receiving, inventory, mto, requisition] = await Promise.allSettled([
                apiClient.get('/api/receiving/today-count'),
                apiClient.get('/api/inventory/today-count'),
                apiClient.get('/api/mto/today-count'),
                apiClient.get('/api/requisition/today-count'),
            ]);
            setTodayCounts({
                receiving: receiving.status === 'fulfilled' ? (receiving.value.data.count ?? 0) : 0,
                inventory: inventory.status === 'fulfilled' ? (inventory.value.data.count ?? 0) : 0,
                mto: mto.status === 'fulfilled' ? (mto.value.data.count ?? 0) : 0,
                requisition: requisition.status === 'fulfilled' ? (requisition.value.data.count ?? 0) : 0,
            });
        } catch {
            // Counts are optional — silently ignore
        }
    };

    const handleLogout = () => {
        Alert.alert(
            'Logout',
            'Are you sure you want to logout?',
            [
                { text: 'Cancel', style: 'cancel' },
                {
                    text: 'Logout',
                    style: 'destructive',
                    onPress: async () => {
                        await storage.removeItem('user');
                        router.replace('/auth/login' as any);
                    },
                },
            ]
        );
    };

    const menuItems = [
        {
            id: 'requisition',
            title: 'Requisition',
            subtitle: 'Take parts out',
            icon: 'file-document-edit',
            color: TRANSACTION_COLORS.requisition,
            route: '/transactions/requisition',
        },
        {
            id: 'receiving',
            title: 'Receiving',
            subtitle: 'Add new stock',
            icon: 'package-variant-closed',
            color: TRANSACTION_COLORS.receiving,
            route: '/transactions/receiving',
        },
        {
            id: 'mto',
            title: 'MTO',
            subtitle: 'Material Transfer Out',
            icon: 'truck-delivery',
            color: TRANSACTION_COLORS.mto,
            route: '/transactions/mto',
        },
        {
            id: 'inventory',
            title: 'Inventory',
            subtitle: 'Physical count',
            icon: 'clipboard-list',
            color: TRANSACTION_COLORS.inventory,
            route: '/transactions/inventory',
        },
    ];

    const today = new Date().toLocaleDateString(undefined, {
        weekday: 'long',
        month: 'long',
        day: 'numeric',
    });

    return (
        <SafeAreaView style={[styles.container, { backgroundColor: colors.background, paddingTop: Platform.OS === 'android' ? StatusBar.currentHeight ?? 0 : 0 }]}>
            <View style={[styles.content, { backgroundColor: colors.background }]}>
                {/* Brand strip */}
                <View style={styles.brandRow}>
                    <Image
                        source={require('../../assets/images/logo.png')}
                        style={styles.logo}
                        resizeMode="contain"
                    />
                    <View style={styles.headerActions}>
                        <TouchableOpacity
                            style={[styles.iconButton, { backgroundColor: colors.cardSecondary }]}
                            onPress={toggleTheme}
                        >
                            <MaterialCommunityIcons
                                name={isDark ? "weather-sunny" : "moon-waning-crescent"}
                                size={20}
                                color={colors.accent}
                            />
                        </TouchableOpacity>
                        <TouchableOpacity
                            style={[styles.iconButton, { backgroundColor: colors.cardSecondary }]}
                            onPress={handleLogout}
                        >
                            <MaterialCommunityIcons name="logout" size={20} color={colors.danger} />
                        </TouchableOpacity>
                    </View>
                </View>

                {/* Greeting */}
                <View style={styles.greetingBlock}>
                    <Text style={[styles.greeting, { color: colors.textPrimary }]}>
                        {greeting()}{userName ? `, ${userName.split(' ')[0]}` : ''}
                    </Text>
                    <Text style={[styles.dateText, { color: colors.textSecondary }]}>{today}</Text>
                </View>

                <Text style={[styles.sectionLabel, { color: colors.textLight }]}>SELECT TRANSACTION TYPE</Text>

                <View style={styles.gridContainer}>
                    {menuItems.map((item) => {
                        const count = todayCounts[item.id] ?? 0;
                        return (
                            <TouchableOpacity
                                key={item.id}
                                style={[styles.card, { backgroundColor: colors.card }]}
                                onPress={() => router.push(item.route as any)}
                                activeOpacity={0.75}
                            >
                                <View style={[styles.iconContainer, { backgroundColor: item.color + '16' }]}>
                                    <MaterialCommunityIcons
                                        name={item.icon as any}
                                        size={26}
                                        color={item.color}
                                    />
                                </View>
                                <View style={styles.cardContent}>
                                    <View style={styles.cardTitleRow}>
                                        <Text style={[styles.cardTitle, { color: colors.textPrimary }]}>{item.title}</Text>
                                        {count > 0 && (
                                            <View style={[styles.badge, { backgroundColor: item.color }]}>
                                                <Text style={styles.badgeText}>{count} today</Text>
                                            </View>
                                        )}
                                    </View>
                                    <Text style={[styles.cardSubtitle, { color: colors.textSecondary }]}>{item.subtitle}</Text>
                                </View>
                                <View style={[styles.chevronDot, { backgroundColor: colors.background }]}>
                                    <MaterialCommunityIcons
                                        name="chevron-right"
                                        size={18}
                                        color={colors.textSecondary}
                                    />
                                </View>
                            </TouchableOpacity>
                        );
                    })}
                </View>
            </View>
        </SafeAreaView>
    );
}

const styles = StyleSheet.create({
    container: {
        flex: 1,
    },
    content: {
        flex: 1,
        padding: SPACING.lg,
    },
    brandRow: {
        flexDirection: 'row',
        justifyContent: 'space-between',
        alignItems: 'center',
        marginBottom: SPACING.lg,
    },
    logo: {
        width: 150,
        height: 52,
    },
    headerActions: {
        flexDirection: 'row',
        gap: SPACING.sm,
    },
    iconButton: {
        width: 38,
        height: 38,
        borderRadius: BORDER_RADIUS.md,
        alignItems: 'center',
        justifyContent: 'center',
    },
    greetingBlock: {
        marginBottom: SPACING.lg,
    },
    greeting: {
        fontSize: 24,
        fontWeight: '700',
        letterSpacing: -0.4,
    },
    dateText: {
        fontSize: 14,
        marginTop: 2,
    },
    sectionLabel: {
        fontSize: 12,
        fontWeight: '700',
        letterSpacing: 0.8,
        marginBottom: SPACING.sm,
    },
    gridContainer: {
        gap: SPACING.md,
    },
    card: {
        borderRadius: BORDER_RADIUS.lg,
        padding: SPACING.md,
        flexDirection: 'row',
        alignItems: 'center',
        ...SHADOWS.md,
    },
    iconContainer: {
        width: 52,
        height: 52,
        borderRadius: BORDER_RADIUS.md,
        justifyContent: 'center',
        alignItems: 'center',
        marginRight: SPACING.md,
    },
    cardContent: {
        flex: 1,
    },
    cardTitleRow: {
        flexDirection: 'row',
        alignItems: 'center',
        flexWrap: 'wrap',
        gap: SPACING.sm,
        marginBottom: 2,
    },
    cardTitle: {
        fontSize: 16,
        fontWeight: '700',
        letterSpacing: -0.1,
    },
    cardSubtitle: {
        fontSize: 13,
    },
    chevronDot: {
        width: 28,
        height: 28,
        borderRadius: BORDER_RADIUS.sm,
        alignItems: 'center',
        justifyContent: 'center',
    },
    badge: {
        paddingHorizontal: 8,
        paddingVertical: 2,
        borderRadius: 12,
    },
    badgeText: {
        fontSize: 11,
        fontWeight: '700',
        color: '#fff',
    },
});
