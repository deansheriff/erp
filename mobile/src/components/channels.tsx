/** Where a customer writes from, drawn with each channel's own mark. */

import { FontAwesome, MaterialIcons } from '@expo/vector-icons';
import { StyleSheet, Text, View } from 'react-native';

import type { Channel } from '../lib/conversations';
import { colors, radius, tones, type Tone } from '../lib/theme';
import { styles } from './ui';

const TONES: Record<string, Tone> = { whatsapp: 'success', instagram: 'danger', facebook: 'info', website: 'info' };

function Mark({ channel, size, color }: { channel: Channel; size: number; color: string }) {
  if (channel === 'whatsapp' || channel === 'instagram' || channel === 'facebook') {
    return <FontAwesome name={channel} size={size} color={color} />;
  }
  const name = channel === 'website' ? 'language' : channel === 'email' ? 'mail-outline' : channel === 'sms' ? 'sms' : 'forum';
  return <MaterialIcons name={name} size={size} color={color} />;
}

export function ChannelBadge({ channel, label }: { channel: Channel; label: string }) {
  const tone = tones[TONES[channel] ?? 'neutral'];
  return (
    <View style={[styles.badge, { backgroundColor: tone.bg, gap: 5 }]}>
      <Mark channel={channel} size={13} color={tone.fg} />
      <Text style={[styles.badgeText, { color: tone.fg }]}>{label}</Text>
    </View>
  );
}

/** The customer's initials, with the channel in the corner. */
export function CustomerAvatar({ initials, channel, label }: { initials: string; channel: Channel; label: string }) {
  const tone = tones[TONES[channel] ?? 'neutral'];
  return (
    <View accessibilityLabel={label}>
      <View style={s.avatar}>
        <Text style={[styles.h3, { fontSize: 14 }]}>{initials}</Text>
      </View>
      <View style={[s.corner, { backgroundColor: tone.bg }]}>
        <Mark channel={channel} size={12} color={tone.fg} />
      </View>
    </View>
  );
}

const s = StyleSheet.create({
  avatar: { width: 44, height: 44, borderRadius: radius.pill, backgroundColor: colors.sunken, borderWidth: 1, borderColor: colors.line, alignItems: 'center', justifyContent: 'center' },
  corner: { position: 'absolute', right: -4, bottom: -3, width: 21, height: 21, borderRadius: 11, borderWidth: 1.5, borderColor: colors.surface, alignItems: 'center', justifyContent: 'center' },
});
