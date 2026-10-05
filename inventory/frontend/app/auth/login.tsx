/**
 * Worker sign-in.
 *
 * Laid out to match the Hub's own sign-in page
 * (access-hub/templates/unified_login.html) so a worker who has seen the
 * console recognises this screen: the shop-patio photo behind a navy scrim, a
 * landscape card with a branded navy rail on the left and the form on the
 * right, stacking to a single column on a phone.
 *
 * Feedback
 * --------
 * Errors are shown in an inline banner, not a dialog. The previous version
 * reported every failure through `Alert.alert`, which react-native-web
 * implements as an empty function — so on the PWA a wrong name or PIN produced
 * no response of any kind. The banner is also what the Hub's own login does
 * with a bad password, which keeps the two screens consistent.
 */
import React, { useState, useEffect, useRef } from 'react';
import {
    View,
    Text,
    StyleSheet,
    SafeAreaView,
    Image,
    ImageBackground,
    KeyboardAvoidingView,
    Platform,
    ScrollView,
    TextInput,
    TouchableOpacity,
    ActivityIndicator,
    Animated,
    Easing,
    useWindowDimensions,
} from 'react-native';
import { useRouter } from 'expo-router';
import { LinearGradient } from 'expo-linear-gradient';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import storage from '../../utils/storage';
import { hubClient, HubError, isOffline, setAuthToken } from '../../lib/api';
import { LIGHT_COLORS as C, SPACING, BORDER_RADIUS } from '../../constants/theme';

/** The Hub's breakpoint: below this the landscape card stacks. */
const STACK_BELOW = 680;

export default function LoginScreen() {
    const router = useRouter();
    const { width } = useWindowDimensions();
    const stacked = width < STACK_BELOW;

    const [name, setName] = useState('');
    const [pin, setPin] = useState('');
    const [loading, setLoading] = useState(false);
    const [showPin, setShowPin] = useState(false);
    const [error, setError] = useState('');
    const [forgotState, setForgotState] = useState<'idle' | 'sending' | 'sent'>('idle');

    const fade = useRef(new Animated.Value(0)).current;
    const rise = useRef(new Animated.Value(20)).current;

    useEffect(() => {
        checkExistingLogin();
        Animated.parallel([
            Animated.timing(fade, {
                toValue: 1, duration: 420, easing: Easing.out(Easing.cubic),
                useNativeDriver: Platform.OS !== 'web',
            }),
            Animated.timing(rise, {
                toValue: 0, duration: 460, easing: Easing.out(Easing.cubic),
                useNativeDriver: Platform.OS !== 'web',
            }),
        ]).start();
    }, []);

    const checkExistingLogin = async () => {
        try {
            const userData = await storage.getItem('user');
            if (userData) router.replace('/(tabs)' as any);
        } catch (e) {
            console.error('Error checking login:', e);
        }
    };

    // Files a request that appears in the Hub console's Notifications tab and
    // its pending badge, so an admin sees it without the worker having to go
    // and find one. The Hub answers the same way whether or not the name is on
    // file, so this cannot be used to discover who has an account.
    const requestPinReset = async () => {
        const employee = name.trim();
        setError('');
        if (!employee) {
            setError('Enter your name first, then tap Forgot PIN.');
            return;
        }
        setForgotState('sending');
        try {
            await hubClient.post('/api/auth/pin-reset-request', { name: employee });
            setForgotState('sent');
        } catch (e: any) {
            setForgotState('idle');
            setError(isOffline(e)
                ? 'Could not reach the Hub. Ask your supervisor to reset your PIN.'
                : 'Could not send the request. Ask your supervisor to reset your PIN.');
        }
    };

    const handleLogin = async () => {
        const employee = name.trim();
        setError('');

        if (!employee) return setError('Enter your name.');
        if (!pin || pin.length !== 4) return setError('Enter your 4-digit PIN.');

        setLoading(true);
        try {
            const response = await hubClient.post('/api/auth/login', {
                name: employee,
                pin,
            });

            // The Hub answers 401 for a bad credential, so reaching here means
            // it accepted us. Guard anyway: the old code did `if (success)`
            // with no else, so an unexpected body left the screen sitting
            // there with the spinner off and nothing said.
            if (!response.data?.success) {
                setError('Sign-in failed. Please try again.');
                return;
            }

            // The signed worker session. Every later call sends it as a bearer
            // token; without it the Hub can only treat this device as
            // anonymous.
            await setAuthToken(response.data.token ?? null);

            // The PIN is deliberately NOT stored. The Hub verifies the current
            // PIN itself, so there is no reason to keep a credential here.
            const userData = {
                name: response.data.name ?? employee,
                role: response.data.role ?? '',
                loginTime: new Date().toISOString(),
            };
            await storage.setItem('user', JSON.stringify(userData));

            // An admin can force a reset; the Hub flags it here and the worker
            // must clear it before doing anything else. Previously ignored, so
            // a forced reset never actually happened.
            if (response.data.must_change_pin) {
                router.replace('/auth/change-pin' as any);
                return;
            }
            router.replace('/(tabs)' as any);
        } catch (e: any) {
            console.error('Login error:', e);
            if (isOffline(e)) {
                setError('Could not reach the Hub. Check the Wi-Fi connection and try again.');
            } else if (e instanceof HubError && e.status === 429) {
                setError(e.detail || 'Too many incorrect PINs. Try again shortly.');
            } else if (e instanceof HubError && e.status === 401) {
                setError('Incorrect name or PIN.');
            } else if (e instanceof HubError && e.status === 403) {
                // A disabled account. Saying so beats "login failed" — the
                // worker needs to go and talk to someone, not retry.
                setError(e.detail || 'This account has been disabled. Contact your administrator.');
            } else {
                setError('Sign-in failed. Please try again.');
            }
        } finally {
            setLoading(false);
        }
    };

    const form = (
        <View style={[styles.cardForm, stacked && styles.cardFormStacked]}>
            <Text style={styles.h1}>Sign in</Text>

            {!!error && (
                <View style={styles.err} accessibilityLiveRegion="polite" accessibilityRole="alert">
                    <MaterialCommunityIcons name="alert-circle" size={17} color={C.danger} />
                    <Text style={styles.errText}>{error}</Text>
                </View>
            )}

            <View style={styles.field}>
                <Text style={styles.label}>Employee name</Text>
                <TextInput
                    style={styles.input}
                    placeholder="Your name"
                    placeholderTextColor={C.textLight}
                    value={name}
                    onChangeText={(v) => { setName(v); if (error) setError(''); }}
                    editable={!loading}
                    autoCapitalize="words"
                    autoCorrect={false}
                    returnKeyType="next"
                />
            </View>

            <View style={styles.field}>
                <Text style={styles.label}>PIN</Text>
                <View style={styles.inputRow}>
                    <TextInput
                        style={[styles.input, styles.inputFlush]}
                        placeholder="4-digit PIN"
                        placeholderTextColor={C.textLight}
                        secureTextEntry={!showPin}
                        keyboardType="numeric"
                        maxLength={4}
                        value={pin}
                        onChangeText={(v) => { setPin(v); if (error) setError(''); }}
                        editable={!loading}
                        onSubmitEditing={handleLogin}
                        returnKeyType="go"
                    />
                    <TouchableOpacity
                        onPress={() => setShowPin(!showPin)}
                        style={styles.eye}
                        accessibilityLabel={showPin ? 'Hide PIN' : 'Show PIN'}
                    >
                        <MaterialCommunityIcons
                            name={showPin ? 'eye-off' : 'eye'}
                            size={21}
                            color={C.textLight}
                        />
                    </TouchableOpacity>
                </View>
            </View>

            <View style={styles.rowEnd}>
                <TouchableOpacity onPress={requestPinReset} disabled={forgotState !== 'idle'}>
                    <Text style={[styles.forgotLink, forgotState !== 'idle' && styles.forgotLinkMuted]}>
                        {forgotState === 'sending' ? 'Sending…' : 'Forgot PIN?'}
                    </Text>
                </TouchableOpacity>
            </View>
            {forgotState === 'sent' && (
                <Text style={styles.forgotNote}>
                    Your supervisor has been notified. They will set a new PIN for you.
                </Text>
            )}

            <TouchableOpacity
                style={[styles.submit, loading && styles.submitDisabled]}
                onPress={handleLogin}
                disabled={loading}
                accessibilityRole="button"
            >
                {loading
                    ? <ActivityIndicator color="#fff" />
                    : <Text style={styles.submitText}>Sign in</Text>}
            </TouchableOpacity>
        </View>
    );

    return (
        <ImageBackground
            source={require('../../assets/images/app-background.jpg')}
            style={styles.bg}
            resizeMode="cover"
        >
            {/* Navy scrim, same two stops as the Hub's body::after, so the card
                reads clearly over the photo at either end. */}
            <LinearGradient
                colors={['rgba(0,29,58,0.35)', 'rgba(0,20,40,0.62)']}
                style={StyleSheet.absoluteFill}
            />
            <SafeAreaView style={styles.safe}>
                <KeyboardAvoidingView
                    behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
                    style={styles.safe}
                >
                    <ScrollView contentContainerStyle={styles.scroll}>
                        <Animated.View
                            style={[
                                styles.card,
                                stacked ? styles.cardStacked : styles.cardWide,
                                { opacity: fade, transform: [{ translateY: rise }] },
                            ]}
                        >
                            <LinearGradient
                                colors={[C.primary, C.primaryLight]}
                                start={{ x: 0.1, y: 0 }}
                                end={{ x: 0.9, y: 1 }}
                                style={[styles.brandRail, stacked && styles.brandRailStacked]}
                            >
                                {/* tintColor knocks the full-colour mark out to
                                    solid white — the Hub does the same with
                                    brightness(0) invert(1), because there is no
                                    white-on-navy version of the logo file. */}
                                <Image
                                    source={require('../../assets/images/logo.png')}
                                    style={[styles.logo, stacked && styles.logoStacked]}
                                    resizeMode="contain"
                                    tintColor="#FFFFFF"
                                    accessibilityLabel="Chicago BiFold"
                                />
                                <Text style={styles.railCaption}>INVENTORY</Text>
                            </LinearGradient>
                            {form}
                        </Animated.View>
                    </ScrollView>
                </KeyboardAvoidingView>
            </SafeAreaView>
        </ImageBackground>
    );
}

const styles = StyleSheet.create({
    bg: { flex: 1, backgroundColor: C.primaryLight },
    safe: { flex: 1 },
    scroll: { flexGrow: 1, justifyContent: 'center', alignItems: 'center', padding: SPACING.lg },

    card: {
        backgroundColor: '#fff',
        borderRadius: 18,
        overflow: 'hidden',
        width: '100%',
        shadowColor: 'rgb(0,20,40)',
        shadowOffset: { width: 0, height: 24 },
        shadowOpacity: 0.35,
        shadowRadius: 60,
        elevation: 16,
    },
    cardWide: { flexDirection: 'row', maxWidth: 760 },
    cardStacked: { flexDirection: 'column', maxWidth: 380 },

    brandRail: { alignItems: 'center', justifyContent: 'center', padding: 40, width: '40%' },
    brandRailStacked: { width: '100%', padding: 26 },
    logo: { width: 200, height: 45 },          // native mark is 381x85 (4.48:1)
    logoStacked: { width: 130, height: 29 },
    railCaption: {
        color: 'rgba(255,255,255,0.72)',
        fontSize: 11,
        fontWeight: '700',
        letterSpacing: 2.5,
        marginTop: SPACING.sm,
    },

    cardForm: { flex: 1, minWidth: 0, paddingVertical: 44, paddingHorizontal: 48, justifyContent: 'center' },
    cardFormStacked: { paddingVertical: 30, paddingHorizontal: 26 },

    h1: { fontSize: 22, fontWeight: '700', letterSpacing: -0.2, color: C.textPrimary, marginBottom: 22 },

    err: {
        flexDirection: 'row',
        alignItems: 'center',
        gap: SPACING.sm,
        marginBottom: 18,
        paddingVertical: 10,
        paddingHorizontal: 12,
        borderRadius: 9,
        backgroundColor: C.dangerBg,
        borderWidth: 1,
        borderColor: C.dangerBorder,
    },
    errText: { flex: 1, color: C.danger, fontSize: 13.5, fontWeight: '600' },

    field: { marginBottom: 16 },
    label: {
        fontSize: 12,
        fontWeight: '600',
        color: C.textSecondary,
        textTransform: 'uppercase',
        letterSpacing: 0.6,
        marginBottom: 6,
    },
    input: {
        width: '100%',
        paddingVertical: 12,
        paddingHorizontal: 13,
        fontSize: 16,
        color: C.textPrimary,
        borderWidth: 1,
        borderColor: '#D9E0EA',
        borderRadius: BORDER_RADIUS.md,
        backgroundColor: '#fff',
    },
    inputRow: { flexDirection: 'row', alignItems: 'center' },
    inputFlush: { flex: 1, borderTopRightRadius: 0, borderBottomRightRadius: 0, borderRightWidth: 0 },
    eye: {
        paddingHorizontal: 12,
        alignSelf: 'stretch',
        justifyContent: 'center',
        borderWidth: 1,
        borderLeftWidth: 0,
        borderColor: '#D9E0EA',
        borderTopRightRadius: BORDER_RADIUS.md,
        borderBottomRightRadius: BORDER_RADIUS.md,
        backgroundColor: '#fff',
    },

    rowEnd: { flexDirection: 'row', justifyContent: 'flex-end', marginTop: -8, marginBottom: 18 },
    forgotLink: { fontSize: 13, color: C.primary, textDecorationLine: 'underline' },
    forgotLinkMuted: { color: C.textLight, textDecorationLine: 'none' },
    forgotNote: {
        marginTop: -10,
        marginBottom: 18,
        paddingVertical: 10,
        paddingHorizontal: 12,
        borderRadius: 9,
        fontSize: 13,
        backgroundColor: C.infoBg,
        borderWidth: 1,
        borderColor: C.infoBorder,
        color: C.textSecondary,
    },

    submit: {
        width: '100%',
        paddingVertical: 13,
        borderRadius: BORDER_RADIUS.md,
        backgroundColor: C.primary,
        alignItems: 'center',
        justifyContent: 'center',
    },
    submitDisabled: { opacity: 0.7 },
    submitText: { color: '#fff', fontSize: 16, fontWeight: '600' },
});
