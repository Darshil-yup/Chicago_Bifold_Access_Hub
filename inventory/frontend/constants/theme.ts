// ─────────────────────────────────────────────────────────────────────────
// Design tokens — refreshed for a more refined, business-grade look.
// Same keys as before (nothing consuming these needs to change), deeper and
// less "consumer app bright" values: a navy/brass brand pair instead of
// navy/neon-gold, and jewel-tone status colors instead of flat Tailwind-500s.
// ─────────────────────────────────────────────────────────────────────────

// Light Theme Colors
export const LIGHT_COLORS = {
    // Brand — the exact values from access-hub/static/hub.css, which is the
    // Hub's single source of truth for these tokens. Where this file drifted
    // (bg, sunken, border, muted, faint, ok) the Hub's value wins, so the
    // worker app and the owner console are the same product on screen.
    primary: '#004485',        // --brand
    primaryLight: '#00305E',   // --brand-dark
    primaryHover: '#003366',   // --brand-hover
    brandRed: '#BF161B',       // --brand-red (the Hub's rule + destructive accent)
    accent: '#004485',
    accentLight: '#3D6DA6',

    // Backgrounds
    background: '#F5F7FA',     // --bg
    card: '#FFFFFF',           // --card
    cardSecondary: '#F7F9FC',  // --sunken

    // Text
    textPrimary: '#101828',    // --text
    textSecondary: '#5A6B84',  // --muted
    textLight: '#8B9AAF',      // --faint
    textInverse: '#FFFFFF',

    // Status
    success: '#046C4E',        // --ok
    danger: '#B42318',         // --bad
    warning: '#B54708',        // --warn
    info: '#175CD3',

    // Status tints — the Hub pairs every status colour with a background and a
    // border for its banners (--ok-bg/--ok-bd etc). The app had only the text
    // colour, so a warning strip here could never match the console's.
    successBg: '#ECFDF3', successBorder: '#A9E5C3',
    dangerBg: '#FEF3F2', dangerBorder: '#FECDCA',
    warningBg: '#FFFAEB', warningBorder: '#FDDCAB',
    infoBg: '#F0F5FB', infoBorder: '#D9E6F5',

    // UI Elements
    border: '#E4E9F0',         // --border
    borderStrong: '#CFD8E3',   // --border-strong
    inputBackground: '#FFFFFF',
};

// Dark Theme Colors
export const DARK_COLORS = {
    primary: '#1E3A5F', // navy surface (lighter so it still reads as a surface), Hub-family
    primaryLight: '#2A4A73', // navy 600
    primaryHover: '#27456B',
    brandRed: '#D6474C',
    accent: '#5B93EE', // brightened Hub navy/blue for dark backgrounds (matches Hub dark info)
    accentLight: '#7FB0F0',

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

    // Status tints, dark equivalents of the Hub's banner pairs.
    successBg: '#10241C', successBorder: '#1F4436',
    dangerBg: '#2A1614', dangerBorder: '#5A2722',
    warningBg: '#2A1F10', warningBorder: '#55401E',
    infoBg: '#141E2E', infoBorder: '#25384F',

    // UI Elements
    border: '#262B33',
    borderStrong: '#343B45',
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
    // Was #067647, which stopped matching `success` when that was aligned to
    // the Hub's --ok. The comment claimed they were the same colour while the
    // Receiving card rendered a visibly different green from every other
    // success state in the app.
    receiving: '#046C4E', // matches `success` — stock coming in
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
