/** The frame of the screens before sign-in (design: app.sign_in): the organisation's mark
 * and name over a white card, with a note under it. */

import type { ReactNode } from 'react';
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { orgInitials } from '../lib/format';
import { colors, radius, space, type } from '../lib/theme';

export function AuthShell({
  organisation,
  title,
  lead,
  children,
  note,
}: {
  organisation: string | null;
  title: string;
  lead?: string;
  children: ReactNode;
  note?: string;
}) {
  return (
    <SafeAreaView style={s.screen}>
      <View pointerEvents="none" style={s.glowIris} />
      <View pointerEvents="none" style={s.glowLime} />
      <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1 }}>
        <ScrollView contentContainerStyle={s.content} keyboardShouldPersistTaps="handled">
          <View style={s.brand}>
            <View style={s.mark}>
              <Text style={s.markText}>{orgInitials(organisation)}</Text>
            </View>
            <Text style={s.orgName}>{organisation ?? 'Kxmeleon'}</Text>
            <View style={s.pill}>
              <View style={s.limeDot} />
              <Text style={s.pillText}>{organisation ? 'Kxmeleon' : 'Employee app'}</Text>
            </View>
          </View>
          <View style={s.card}>
            <View style={{ gap: space.xs }}>
              <Text style={s.title}>{title}</Text>
              {lead ? <Text style={s.lead}>{lead}</Text> : null}
            </View>
            {children}
          </View>
          {note ? <Text style={s.note}>{note}</Text> : null}
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const s = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.canvas },
  content: {
    flexGrow: 1,
    justifyContent: 'center',
    padding: space.md,
    paddingVertical: space.xl,
    gap: space.lg,
    width: '100%',
    maxWidth: 420,
    alignSelf: 'center',
  },
  glowIris: {
    position: 'absolute',
    top: -48,
    alignSelf: 'center',
    width: 288,
    height: 288,
    borderRadius: 144,
    backgroundColor: 'rgba(90,75,219,0.08)',
  },
  glowLime: {
    position: 'absolute',
    top: 160,
    right: -48,
    width: 224,
    height: 224,
    borderRadius: 112,
    backgroundColor: 'rgba(197,240,74,0.18)',
  },
  brand: { alignItems: 'center', gap: space.sm },
  mark: {
    width: 56,
    height: 56,
    borderRadius: radius.lg,
    backgroundColor: colors.iris,
    alignItems: 'center',
    justifyContent: 'center',
  },
  markText: { ...type.h1, color: colors.onIris },
  orgName: { ...type.h2, color: colors.ink, textAlign: 'center' },
  pill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 10,
    paddingVertical: 2,
    borderRadius: radius.pill,
    backgroundColor: colors.sunken,
  },
  limeDot: { width: 8, height: 8, borderRadius: 4, backgroundColor: colors.lime },
  pillText: { ...type.label, color: colors.ink3 },
  card: {
    backgroundColor: colors.surface,
    borderRadius: radius.lg,
    padding: space.lg,
    gap: space.lg,
    shadowColor: '#16162A',
    shadowOpacity: 0.08,
    shadowRadius: 16,
    shadowOffset: { width: 0, height: 4 },
    elevation: 3,
  },
  title: { ...type.h1, color: colors.ink },
  lead: { ...type.bodySm, color: colors.ink3 },
  note: { ...type.bodySm, color: colors.ink3, textAlign: 'center', paddingHorizontal: space.md },
});
