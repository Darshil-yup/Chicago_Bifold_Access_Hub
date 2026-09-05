import React, { useState, useEffect } from 'react';
import {
    View,
    Text,
    StyleSheet,
    SafeAreaView,
    Alert,
    KeyboardAvoidingView,
    Platform,
    ScrollView,
    TouchableOpacity,
} from 'react-native';
import { useRouter } from 'expo-router';
import storage from '../../utils/storage';
import { hubClient, HubError, isOffline } from '../../lib/api';
import { COLORS, SPACING, TYPOGRAPHY, BORDER_RADIUS } from '../../constants/theme';
import GradientBackground from '../../components/ui/GradientBackground';
import Card from '../../components/ui/Card';
import Button from '../../components/ui/Button';
import Input from '../../components/ui/Input';
import { MaterialCommunityIcons } from '@expo/vector-icons';

export default function LoginScreen() {
    const router = useRouter();
    const [selectedEmployee, setSelectedEmployee] = useState('');
    const [pin, setPin] = useState('');
    const [loading, setLoading] = useState(false);
    const [showPin, setShowPin] = useState(false);

    useEffect(() => {
        checkExistingLogin();
    }, []);

    const checkExistingLogin = async () => {
        try {
            const userData = await storage.getItem('user');
            if (userData) {
                router.replace('/(tabs)' as any);
            }
        } catch (error) {
            console.error('Error checking login:', error);
        }
    };

    const handleLogin = async () => {
        if (!selectedEmployee) {
            Alert.alert('Error', 'Please enter your name');
            return;
        }

        if (!pin || pin.length !== 4) {
            Alert.alert('Error', 'Please enter a 4-digit PIN');
            return;
        }

        setLoading(true);

        try {
            const response = await hubClient.post('/api/auth/login', {
                name: selectedEmployee.trim(),
                pin: pin,
            });

            if (response.data.success) {
                // The PIN is deliberately NOT stored. It used to be kept here in
                // plaintext so change-pin could compare against it locally; the
                // Hub verifies the current PIN itself now, so there is no reason
                // to keep a credential on the device.
                const userData = {
                    name: response.data.name ?? selectedEmployee.trim(),
                    role: response.data.role ?? '',
                    loginTime: new Date().toISOString(),
                };

                await storage.setItem('user', JSON.stringify(userData));
                router.replace('/(tabs)' as any);
            }
        } catch (error: any) {
            console.error('Login error:', error);
            if (isOffline(error)) {
                Alert.alert(
                    'Hub unreachable',
                    'Could not reach the Hub. Check the Wi-Fi connection and try again.'
                );
            } else if (error instanceof HubError && error.status === 429) {
                // Too many wrong PINs — the Hub tells us how long the lockout lasts.
                Alert.alert('Too many attempts', error.detail);
            } else if (error instanceof HubError && error.status === 401) {
                Alert.alert('Error', 'Incorrect name or PIN');
            } else {
                Alert.alert('Error', 'Login failed. Please try again.');
            }
        } finally {
            setLoading(false);
        }
    };

    return (
        <GradientBackground>
            <SafeAreaView style={styles.container}>
                <KeyboardAvoidingView
                    behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
                    style={styles.keyboardView}
                >
                    <ScrollView contentContainerStyle={styles.scrollContent}>
                        <View style={styles.header}>
                            <View style={styles.iconContainer}>
                                <MaterialCommunityIcons name="cube-scan" size={48} color={COLORS.accent} />
                            </View>
                            <Text style={styles.title}>Chicago Bifold</Text>
                            <Text style={styles.subtitle}>Inventory Management</Text>
                        </View>

                        <Card style={styles.formCard}>
                            <Text style={styles.formTitle}>Welcome Back</Text>
                            <Text style={styles.formSubtitle}>Please sign in to continue</Text>

                            <Input
                                label="Employee Name"
                                placeholder="Enter your name"
                                value={selectedEmployee}
                                onChangeText={setSelectedEmployee}
                                editable={!loading}
                                autoCapitalize="words"
                                autoCorrect={false}
                                placeholderTextColor={COLORS.textLight}
                            />

                            <Input
                                label="PIN"
                                placeholder="Enter 4-digit PIN"
                                secureTextEntry={!showPin}
                                keyboardType="numeric"
                                maxLength={4}
                                value={pin}
                                onChangeText={setPin}
                                editable={!loading}
                                placeholderTextColor={COLORS.textLight}
                                rightElement={
                                    <TouchableOpacity
                                        onPress={() => setShowPin(!showPin)}
                                        style={{ paddingHorizontal: SPACING.sm }}
                                    >
                                        <MaterialCommunityIcons
                                            name={showPin ? 'eye-off' : 'eye'}
                                            size={22}
                                            color={COLORS.textLight}
                                        />
                                    </TouchableOpacity>
                                }
                            />

                            <Button
                                title="Login"
                                onPress={handleLogin}
                                loading={loading}
                                style={styles.loginButton}
                                icon={<MaterialCommunityIcons name="login" size={20} color={COLORS.primary} />}
                            />
                        </Card>
                    </ScrollView>
                </KeyboardAvoidingView>
            </SafeAreaView>
        </GradientBackground>
    );
}

const styles = StyleSheet.create({
    container: {
        flex: 1,
    },
    keyboardView: {
        flex: 1,
    },
    scrollContent: {
        flexGrow: 1,
        justifyContent: 'center',
        padding: SPACING.lg,
    },
    header: {
        alignItems: 'center',
        marginBottom: SPACING.xl,
    },
    iconContainer: {
        width: 80,
        height: 80,
        borderRadius: BORDER_RADIUS.circle,
        backgroundColor: 'rgba(255, 255, 255, 0.1)',
        justifyContent: 'center',
        alignItems: 'center',
        marginBottom: SPACING.md,
        borderWidth: 1,
        borderColor: 'rgba(245, 158, 11, 0.3)',
    },
    title: {
        fontSize: 32,
        fontWeight: '700',
        color: COLORS.textInverse,
        marginBottom: SPACING.xs,
    },
    subtitle: {
        fontSize: 16,
        color: COLORS.accent,
        fontWeight: '500',
        letterSpacing: 1,
    },
    formCard: {
        padding: SPACING.xl,
    },
    formTitle: {
        ...TYPOGRAPHY.h2,
        marginBottom: SPACING.xs,
        textAlign: 'center',
    },
    formSubtitle: {
        ...TYPOGRAPHY.bodySmall,
        marginBottom: SPACING.xl,
        textAlign: 'center',
    },
    loginButton: {
        marginTop: SPACING.md,
    },
});
