/** A panel that slides over the bottom of the screen, for menus and short choices. */

import type { ReactNode } from 'react';
import { KeyboardAvoidingView, Modal, Platform, Pressable, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { colors } from '../lib/theme';
import { Icon, styles, type IconName } from './ui';

export function Sheet({ open, title, onClose, children }: { open: boolean; title?: string; onClose: () => void; children: ReactNode }) {
  const insets = useSafeAreaInsets();
  return (
    <Modal visible={open} transparent animationType="fade" onRequestClose={onClose}>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <View style={s.fill}>
          <Pressable accessibilityRole="button" accessibilityLabel="Close" style={s.backdrop} onPress={onClose} />
          <View style={[s.sheet, { paddingBottom: Math.max(insets.bottom, 12) + 12 }]} accessibilityViewIsModal>
            {title ? <Text style={[styles.h3, { paddingBottom: 6 }]}>{title}</Text> : null}
            {children}
          </View>
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

export function SheetRow({
  icon,
  label,
  onPress,
  danger = false,
  selected = false,
}: {
  icon?: IconName;
  label: string;
  onPress: () => void;
  danger?: boolean;
  selected?: boolean;
}) {
  const color = danger ? colors.dangerText : colors.ink;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ selected }}
      onPress={onPress}
      style={({ pressed }) => [s.row, pressed ? { backgroundColor: colors.sunken } : null]}
    >
      {icon ? <Icon name={icon} size={22} color={danger ? colors.dangerText : colors.ink2} /> : null}
      <Text style={[styles.label, { flex: 1, color, fontWeight: selected ? '700' : '500' }]} numberOfLines={1}>
        {label}
      </Text>
      {selected ? <Icon name="check" size={20} color={colors.iris} /> : null}
    </Pressable>
  );
}

/** Close the sheet, then do something that opens the phone's own window (the camera, a
 * picker, sharing): iOS can't show one while a sheet is still closing. */
export function afterClosing(close: () => void, next: () => void): void {
  close();
  setTimeout(next, Platform.OS === 'ios' ? 450 : 0);
}

const s = StyleSheet.create({
  fill: { flex: 1, justifyContent: 'flex-end' },
  backdrop: { ...StyleSheet.absoluteFill, backgroundColor: 'rgba(10,10,20,0.45)' },
  sheet: { backgroundColor: colors.surface, borderTopLeftRadius: 20, borderTopRightRadius: 20, padding: 16, gap: 2, maxHeight: '82%' },
  row: { flexDirection: 'row', alignItems: 'center', gap: 14, minHeight: 48, paddingHorizontal: 8, borderRadius: 10 },
});
