/** Colours and type from the Kxmeleon design system (design/stitch/DESIGN.md), as used in
 * the app's Stitch designs. */

export const colors = {
  canvas: '#F6F6FA',
  surface: '#FFFFFF',
  sunken: '#EFEFF6',
  line: '#E4E4EE',
  lineStrong: '#8B8BA6',
  ink: '#16162A',
  ink2: '#4B4B66',
  ink3: '#626280',
  iris: '#5A4BDB',
  irisHover: '#4A3CC4',
  irisTint: '#EEECFD',
  onIris: '#FFFFFF',
  lime: '#C5F04A',
  limeInk: '#4D7A0A',
  limeContainer: '#C4EF49',
  successBg: '#DDF7E8',
  successText: '#0F6B3E',
  warningBg: '#FFF1D6',
  warningText: '#8A4B00',
  dangerBg: '#FFE4E6',
  dangerText: '#B4232F',
  destructive: '#C42836',
  infoBg: '#DFEBFF',
  infoText: '#1D55B8',
  neutralBg: '#EFEFF6',
  neutralText: '#4B4B66',
} as const;

export type Tone = 'success' | 'warning' | 'danger' | 'info' | 'neutral' | 'iris';

export const tones: Record<Tone, { bg: string; fg: string }> = {
  success: { bg: colors.successBg, fg: colors.successText },
  warning: { bg: colors.warningBg, fg: colors.warningText },
  danger: { bg: colors.dangerBg, fg: colors.dangerText },
  info: { bg: colors.infoBg, fg: colors.infoText },
  neutral: { bg: colors.neutralBg, fg: colors.neutralText },
  iris: { bg: colors.irisTint, fg: colors.iris },
};

export const space = { xs: 4, sm: 8, md: 16, lg: 24, xl: 32 } as const;
export const radius = { md: 12, lg: 16, pill: 999 } as const;

export const type = {
  display: { fontSize: 32, lineHeight: 40, fontWeight: '700' as const, letterSpacing: -0.5 },
  h1: { fontSize: 24, lineHeight: 32, fontWeight: '700' as const, letterSpacing: -0.36 },
  h2: { fontSize: 18, lineHeight: 28, fontWeight: '600' as const, letterSpacing: -0.27 },
  h3: { fontSize: 16, lineHeight: 24, fontWeight: '600' as const, letterSpacing: -0.24 },
  body: { fontSize: 16, lineHeight: 24 },
  bodySm: { fontSize: 14, lineHeight: 20 },
  label: { fontSize: 14, lineHeight: 20, fontWeight: '500' as const },
  overline: { fontSize: 12, lineHeight: 16, fontWeight: '600' as const, letterSpacing: 0.7 },
  stat: { fontSize: 30, lineHeight: 36, fontWeight: '700' as const },
};

export const shadow = {
  shadowColor: '#16162A',
  shadowOpacity: 0.05,
  shadowRadius: 8,
  shadowOffset: { width: 0, height: 1 },
  elevation: 1,
} as const;
