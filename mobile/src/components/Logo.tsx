/** The Kxmeleon logo (KAMELEON - LOGO.pdf): the chameleon mark, or the mark with the
 * "kxmeleon" wordmark. The wordmark's lettering is dark teal, so dark mode uses the
 * light-lettered version. */

import { Image } from 'react-native';

import { scheme } from '../lib/theme';

/* Rendered from the brand PDF's vectors; @2x and @3x sit beside each file. */
const MARK = require('../../assets/brand/mark.png');
const LOGO = require('../../assets/brand/logo.png');
const LOGO_ON_DARK = require('../../assets/brand/logo-on-dark.png');

/** The full logo's width to height. */
const LOGO_RATIO = 5.14;
/** The mark's width to height. */
const MARK_RATIO = 1.03;

export function Logo({ height = 36 }: { height?: number }) {
  return (
    <Image
      source={scheme === 'dark' ? LOGO_ON_DARK : LOGO}
      style={{ height, width: height * LOGO_RATIO }}
      resizeMode="contain"
      accessibilityRole="image"
      accessibilityLabel="Kxmeleon"
    />
  );
}

export function LogoMark({ size = 40 }: { size?: number }) {
  return (
    <Image
      source={MARK}
      style={{ height: size, width: size * MARK_RATIO }}
      resizeMode="contain"
      accessibilityRole="image"
      accessibilityLabel="Kxmeleon"
    />
  );
}
