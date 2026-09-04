// ─────────────────────────────────────────────────────────────────────────
// Design tokens — refreshed for a more refined, business-grade look.
// Same keys as before (nothing consuming these needs to change), deeper and
// less "consumer app bright" values: a navy/brass brand pair instead of
// navy/neon-gold, and jewel-tone status colors instead of flat Tailwind-500s.
// ─────────────────────────────────────────────────────────────────────────

// Light Theme Colors
export const LIGHT_COLORS = {
    // Brand (deep navy + antique brass — an executive/ledger pairing rather
    // than navy + highlighter-yellow)
    primary: '#0B1730', // Ink Navy
    primaryLight: '#1E2A44', // Navy 700
    accent: '#B8892B', // Antique Brass
    accentLight: '#CBA452', // Brass, lighter

    // Backgrounds
    background: '#F9FAFB', // Gray 50
    card: '#FFFFFF',
    cardSecondary: '#F2F4F7', // Gray 100

    // Text
    textPrimary: '#101828', // Gray 900
    textSecondary: '#475467', // Gray 600
    textLight: '#98A2B3', // Gray 400
    textInverse: '#FFFFFF',

    // Status — deep, desaturated jewel tones (not flat Tailwind-500 candy)
    success: '#067647', // Forest Green 700
    danger: '#B42318', // Garnet 700
    warning: '#B54708', // Burnt Amber 700
    info: '#175CD3', // Indigo 700

    // UI Elements
    border: '#E4E7EC', // Gray 200
    inputBackground: '#F2F4F7', // Gray 100
};

// Dark Theme Colors
export const DARK_COLORS = {
    primary: '#1E2A44', // Navy 700 (lighter so it still reads as a surface)
    primaryLight: '#2A3A5C', // Navy 600
    accent: '#D8AE4A', // Brass, brightened for dark backgrounds
    accentLight: '#E6C371',

    // Backgrounds
    background: '#0C0E12', // near-black, cool
    card: '#161A20',
    cardSecondary: '#1F242C',

    // Text
    textPrimary: '#F5F5F6',
    textSecondary: '#9299A6',
    textLight: '#5B6270',
    textInverse: '#0B1730',

    // Status
    success: '#2FA875',
    danger: '#E0453A',
    warning: '#D08A3E',
    info: '#5B93EE',

    // UI Elements
    border: '#262B33',
    inputBackground: '#1B1F26',
};

// Default export for backward compatibility
export const COLORS = LIGHT_COLORS;

// Function to get theme colors based on isDark flag
export const getThemeColors = (isDark: boolean) => {
    return isDark ? DARK_COLORS : LIGHT_COLORS;
};

// Transaction-type accents — same four hues everywhere in the app (the
// red/green/amber/blue meaning stays put), just the refined jewel-tone
// shades above instead of flat Tailwind-500s. Fixed across light/dark since
// these are used as literal per-card accents, not theme-swapped surfaces.
export const TRANSACTION_COLORS = {
    requisition: '#B42318', // matches `danger` — parts going out
    receiving: '#067647', // matches `success` — stock coming in
    mto: '#B54708', // matches `warning` — material transfer
    inventory: '#175CD3', // matches `info` — physical count
};

export const SPACING = {
    xs: 4,
    sm: 8,
    md: 16,
    lg: 24,
    xl: 32,
    xxl: 48,
};

// Slightly tighter than before — a crisper, less "rounded-consumer-app" feel.
export const BORDER_RADIUS = {
    sm: 6,
    md: 10,
    lg: 14,
    xl: 20,
    circle: 9999,
};

export const SHADOWS = {
    sm: {
        shadowColor: '#0B1730',
        shadowOffset: { width: 0, height: 1 },
        shadowOpacity: 0.04,
        shadowRadius: 3,
        elevation: 1,
    },
    md: {
        shadowColor: '#0B1730',
        shadowOffset: { width: 0, height: 4 },
        shadowOpacity: 0.08,
        shadowRadius: 10,
        elevation: 4,
    },
    lg: {
        shadowColor: '#0B1730',
        shadowOffset: { width: 0, height: 12 },
        shadowOpacity: 0.14,
        shadowRadius: 24,
        elevation: 10,
    },
};

export const TYPOGRAPHY = {
    h1: { fontSize: 30, fontWeight: '700' as const, letterSpacing: -0.4, color: COLORS.textPrimary },
    h2: { fontSize: 22, fontWeight: '700' as const, letterSpacing: -0.3, color: COLORS.textPrimary },
    h3: { fontSize: 18, fontWeight: '600' as const, letterSpacing: -0.1, color: COLORS.textPrimary },
    body: { fontSize: 16, fontWeight: '400' as const, color: COLORS.textPrimary },
    bodySmall: { fontSize: 14, color: COLORS.textSecondary },
    label: { fontSize: 13, fontWeight: '600' as const, letterSpacing: 0.1, color: COLORS.textSecondary },
};
