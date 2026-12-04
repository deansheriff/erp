/** Colours and type from the Kxmeleon design system (design/stitch/DESIGN.md), as used in
 * the app's Stitch designs, in light and dark. The app follows the phone's appearance
 * setting when it starts. The interface is black and white: the accent (still called
 * iris here) is ink in light and white in dark; colour is kept for status, highlights
 * and data. */

import { Appearance } from 'react-native';

type Palette = {
  canvas: string;
  surface: string;
  sunken: string;
  /** Between canvas and sunken: read inbox rows, deleted messages. */
  muted: string;
  line: string;
  lineStrong: string;
  ink: string;
  ink2: string;
  ink3: string;
  iris: string;
  irisHover: string;
  irisTint: string;
  onIris: string;
  lime: string;
  limeInk: string;
  limeContainer: string;
  successBg: string;
  successText: string;
  warningBg: string;
  warningText: string;
  dangerBg: string;
  dangerText: string;
  destructive: string;
  infoBg: string;
  infoText: string;
  neutralBg: string;
  neutralText: string;
};

const light: Palette = {
  canvas: '#F6F6FA',
  surface: '#FFFFFF',
  sunken: '#EFEFF6',
  muted: '#F3F3F7',
  line: '#E4E4EE',
  lineStrong: '#8B8BA6',
  ink: '#16162A',
  ink2: '#4B4B66',
  ink3: '#626280',
  iris: '#16162A',
  irisHover: '#000000',
  irisTint: '#EEEEF2',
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
};

/** Dark: near-black neutral surfaces and a grey text scale, with colour kept for meaning
 * (DESIGN.md 3.2, the same values as the web). */
const dark: Palette = {
  canvas: '#0A0A0B',
  surface: '#111113',
  sunken: '#18181B',
  muted: '#151517',
  line: '#27272C',
  lineStrong: '#6E6E7A',
  ink: '#F4F4F5',
  ink2: '#B6B6BF',
  ink3: '#8F8F9B',
  iris: '#F4F4F5',
  irisHover: '#FFFFFF',
  irisTint: '#26262B',
  onIris: '#0A0A0B',
  lime: '#D2F57A',
  limeInk: '#D2F57A',
  limeContainer: '#2A3312',
  successBg: '#0F2018',
  successText: '#6FE3A6',
  warningBg: '#2A1F0E',
  warningText: '#FFC970',
  dangerBg: '#2E1418',
  dangerText: '#FF9AA6',
  destructive: '#C42836',
  infoBg: '#13203A',
  infoText: '#94BBFF',
  neutralBg: '#1F1F23',
  neutralText: '#D4D4D8',
};

export const scheme: 'light' | 'dark' = Appearance.getColorScheme() === 'dark' ? 'dark' : 'light';

export const colors: Palette = scheme === 'dark' ? dark : light;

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

/** A card's lift: a soft shadow in light; in dark, where shadows don't show, a hairline
 * border instead (DESIGN.md). */
export const shadow =
  scheme === 'dark'
    ? ({ borderWidth: 1, borderColor: dark.line } as const)
    : ({
        shadowColor: '#16162A',
        shadowOpacity: 0.05,
        shadowRadius: 8,
        shadowOffset: { width: 0, height: 1 },
        elevation: 1,
      } as const);
