/** Shared building blocks in the Kxmeleon style (the app's Stitch designs): cards on a
 * soft canvas, iris for the main action, tinted icon tiles and small pill badges. */

import { MaterialIcons } from '@expo/vector-icons';
import type { ComponentProps, ReactNode } from 'react';
import {
  ActivityIndicator,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
  type TextInputProps,
  type ViewStyle,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { colors, radius, shadow, space, tones, type, type Tone } from '../lib/theme';

export type IconName = ComponentProps<typeof MaterialIcons>['name'];

export function Icon({ name, size = 22, color = colors.ink2 }: { name: IconName; size?: number; color?: string }) {
  return <MaterialIcons name={name} size={size} color={color} />;
}

/** A scrolling page on the canvas, with pull to refresh when `onRefresh` is given. */
export function Screen({
  children,
  onRefresh,
  refreshing = false,
  edges = ['top'],
  scroll = true,
}: {
  children: ReactNode;
  onRefresh?: () => void;
  refreshing?: boolean;
  edges?: ('top' | 'bottom')[];
  scroll?: boolean;
}) {
  return (
    <SafeAreaView style={styles.screen} edges={edges}>
      {scroll ? (
        <ScrollView
          contentContainerStyle={styles.content}
          keyboardShouldPersistTaps="handled"
          refreshControl={
            onRefresh ? <RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={colors.iris} /> : undefined
          }
        >
          {children}
        </ScrollView>
      ) : (
        <View style={[styles.content, { flex: 1 }]}>{children}</View>
      )}
    </SafeAreaView>
  );
}

/** The top of a tab: the organisation in small capitals, then the page's name. */
export function PageHeader({ overline, title, right }: { overline?: string | null; title: string; right?: ReactNode }) {
  return (
    <View style={styles.pageHeader}>
      <View style={{ flex: 1, minWidth: 0 }}>
        {overline ? (
          <Text style={styles.overline} numberOfLines={1}>
            {overline.toUpperCase()}
          </Text>
        ) : null}
        <Text style={styles.h1} numberOfLines={1}>
          {title}
        </Text>
      </View>
      {right}
    </View>
  );
}

export function Card({ children, style }: { children: ReactNode; style?: ViewStyle }) {
  return <View style={[styles.card, style]}>{children}</View>;
}

export function SectionTitle({ title, count, action }: { title: string; count?: number; action?: ReactNode }) {
  return (
    <View style={styles.sectionTitle}>
      <View style={styles.row}>
        <Text style={styles.h2}>{title}</Text>
        {count ? (
          <View style={styles.countDot}>
            <Text style={styles.countText}>{count}</Text>
          </View>
        ) : null}
      </View>
      {action}
    </View>
  );
}

export function Badge({ tone = 'neutral', label, icon }: { tone?: Tone; label: string; icon?: IconName }) {
  const t = tones[tone];
  return (
    <View style={[styles.badge, { backgroundColor: t.bg }]}>
      {icon ? <Icon name={icon} size={13} color={t.fg} /> : null}
      <Text style={[styles.badgeText, { color: t.fg }]}>{label}</Text>
    </View>
  );
}

export function Button({
  label,
  onPress,
  icon,
  variant = 'primary',
  busy = false,
  disabled = false,
}: {
  label: string;
  onPress: () => void;
  icon?: IconName;
  variant?: 'primary' | 'secondary' | 'danger' | 'ghost';
  busy?: boolean;
  disabled?: boolean;
}) {
  const palette = {
    primary: { bg: colors.iris, fg: colors.onIris },
    secondary: { bg: colors.sunken, fg: colors.ink },
    danger: { bg: colors.dangerBg, fg: colors.dangerText },
    ghost: { bg: 'transparent', fg: colors.iris },
  }[variant];
  const off = disabled || busy;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ disabled: off, busy }}
      onPress={off ? undefined : onPress}
      style={({ pressed }) => [
        styles.button,
        { backgroundColor: palette.bg, opacity: off ? 0.55 : pressed ? 0.85 : 1 },
      ]}
    >
      {busy ? (
        <ActivityIndicator color={palette.fg} />
      ) : (
        <>
          {icon ? <Icon name={icon} size={20} color={palette.fg} /> : null}
          <Text style={[styles.buttonText, { color: palette.fg }]}>{label}</Text>
        </>
      )}
    </Pressable>
  );
}

/** A tappable row: a tinted icon tile, a title and a line under it, a badge, a chevron. */
export function ListRow({
  icon,
  tone = 'iris',
  title,
  subtitle,
  badge,
  onPress,
  unread = false,
}: {
  icon?: IconName;
  tone?: Tone;
  title: string;
  subtitle?: string | null;
  badge?: ReactNode;
  onPress?: () => void;
  unread?: boolean;
}) {
  const t = tones[tone];
  return (
    <Pressable
      accessibilityRole={onPress ? 'button' : undefined}
      onPress={onPress}
      style={({ pressed }) => [styles.listRow, pressed && onPress ? { backgroundColor: colors.sunken } : null]}
    >
      {icon ? (
        <View style={[styles.tile, { backgroundColor: t.bg }]}>
          <Icon name={icon} color={t.fg} />
        </View>
      ) : null}
      <View style={{ flex: 1, minWidth: 0 }}>
        <Text style={[styles.label, { fontWeight: unread ? '700' : '600' }]} numberOfLines={2}>
          {title}
        </Text>
        {subtitle ? (
          <Text style={styles.muted} numberOfLines={2}>
            {subtitle}
          </Text>
        ) : null}
      </View>
      {badge}
      {onPress ? <Icon name="chevron-right" size={18} color={colors.ink3} /> : null}
      {unread ? <View style={styles.unreadDot} /> : null}
    </Pressable>
  );
}

export function Field({
  label,
  error,
  hint,
  ...input
}: TextInputProps & { label: string; error?: string; hint?: string }) {
  return (
    <View style={{ gap: 6 }}>
      <Text style={styles.fieldLabel}>{label}</Text>
      <TextInput
        placeholderTextColor={colors.ink3}
        {...input}
        style={[styles.input, error ? { borderColor: colors.destructive } : null, input.multiline ? { minHeight: 120, textAlignVertical: 'top', paddingTop: 12 } : null]}
        accessibilityLabel={label}
      />
      {error ? <Text style={styles.error}>{error}</Text> : hint ? <Text style={styles.hint}>{hint}</Text> : null}
    </View>
  );
}

export function Alert({ tone = 'danger', text, icon }: { tone?: Tone; text: string; icon?: IconName }) {
  const t = tones[tone];
  return (
    <View style={[styles.alert, { backgroundColor: t.bg }]} accessibilityRole="alert">
      <Icon name={icon ?? (tone === 'danger' ? 'error-outline' : tone === 'success' ? 'check-circle' : 'info-outline')} size={20} color={t.fg} />
      <Text style={[styles.bodySm, { color: t.fg, flex: 1 }]}>{text}</Text>
    </View>
  );
}

export function Empty({ icon, title, text }: { icon: IconName; title: string; text?: string }) {
  return (
    <View style={styles.empty}>
      <View style={[styles.tile, { backgroundColor: colors.irisTint, width: 56, height: 56, borderRadius: 18 }]}>
        <Icon name={icon} size={28} color={colors.iris} />
      </View>
      <Text style={styles.h3}>{title}</Text>
      {text ? <Text style={[styles.muted, { textAlign: 'center' }]}>{text}</Text> : null}
    </View>
  );
}

export function Loading() {
  return (
    <View style={styles.loading}>
      <ActivityIndicator color={colors.iris} />
    </View>
  );
}

/** Tabs drawn as pills, for switching a list between views. */
export function Segments<T extends string>({
  value,
  options,
  onChange,
}: {
  value: T;
  options: { value: T; label: string; count?: number }[];
  onChange: (value: T) => void;
}) {
  return (
    <View style={styles.segments} accessibilityRole="tablist">
      {options.map((o) => {
        const on = o.value === value;
        return (
          <Pressable
            key={o.value}
            accessibilityRole="tab"
            accessibilityState={{ selected: on }}
            onPress={() => onChange(o.value)}
            style={[styles.segment, on ? { backgroundColor: colors.surface, ...shadow } : null]}
          >
            <Text style={[styles.label, { color: on ? colors.ink : colors.ink3 }]}>
              {o.label}
              {o.count ? ` ${o.count}` : ''}
            </Text>
          </Pressable>
        );
      })}
    </View>
  );
}

export const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.canvas },
  content: { padding: space.md, gap: space.lg, paddingBottom: space.xl * 2 },
  row: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  pageHeader: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  overline: { ...type.overline, color: colors.ink3 },
  display: { ...type.display, color: colors.ink },
  h1: { ...type.h1, color: colors.ink },
  h2: { ...type.h2, color: colors.ink },
  h3: { ...type.h3, color: colors.ink },
  body: { ...type.body, color: colors.ink },
  bodySm: { ...type.bodySm, color: colors.ink2 },
  label: { ...type.label, color: colors.ink },
  muted: { ...type.bodySm, color: colors.ink3 },
  card: { backgroundColor: colors.surface, borderRadius: radius.lg, padding: 20, gap: space.md, ...shadow },
  sectionTitle: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  countDot: {
    minWidth: 20,
    height: 20,
    borderRadius: 10,
    backgroundColor: colors.iris,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 5,
  },
  countText: { color: colors.onIris, fontSize: 11, fontWeight: '700' },
  badge: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 3,
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: radius.pill,
    alignSelf: 'flex-start',
  },
  badgeText: { fontSize: 11, lineHeight: 16, fontWeight: '600' },
  button: {
    height: 48,
    borderRadius: radius.md,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 10,
    paddingHorizontal: space.md,
  },
  buttonText: { ...type.label, fontWeight: '600' },
  listRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 14,
    padding: 14,
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    ...shadow,
  },
  tile: { width: 40, height: 40, borderRadius: radius.md, alignItems: 'center', justifyContent: 'center' },
  unreadDot: { width: 8, height: 8, borderRadius: 4, backgroundColor: colors.iris },
  fieldLabel: { ...type.label, color: colors.ink2 },
  input: {
    minHeight: 44,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: 'transparent',
    backgroundColor: colors.sunken,
    paddingHorizontal: 14,
    ...type.body,
    color: colors.ink,
  },
  error: { ...type.bodySm, color: colors.dangerText },
  hint: { ...type.bodySm, color: colors.ink3 },
  alert: { flexDirection: 'row', gap: space.sm, padding: 14, borderRadius: radius.md, alignItems: 'flex-start' },
  empty: { alignItems: 'center', gap: space.sm, paddingVertical: space.xl, paddingHorizontal: space.lg },
  loading: { flex: 1, alignItems: 'center', justifyContent: 'center', paddingVertical: space.xl },
  segments: { flexDirection: 'row', backgroundColor: colors.sunken, borderRadius: radius.md, padding: 4, gap: 4 },
  segment: { flex: 1, height: 36, borderRadius: 10, alignItems: 'center', justifyContent: 'center' },
});
