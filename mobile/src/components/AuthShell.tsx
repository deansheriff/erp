/** The frame of the screens before sign-in (design: app.sign_in): the organisation's mark
 * and name over a white card, with a note and the Kxmeleon logo under it. Before an
 * organisation is chosen, the Kxmeleon logo leads instead. */

import { useState, type ReactNode } from 'react';
import { Image, KeyboardAvoidingView, Platform, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { orgInitials } from '../lib/format';
import { useSession } from '../lib/session';
import { Logo } from './Logo';
import { colors, radius, scheme, space, type } from '../lib/theme';

// Faint neutral glows behind the card (the interface is black and white).
const GLOW = scheme === 'dark' ? { iris: 'rgba(255,255,255,0.04)', lime: 'rgba(255,255,255,0.025)' } : { iris: 'rgba(22,22,42,0.05)', lime: 'rgba(22,22,42,0.03)' };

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
          {organisation ? (
            <View style={s.brand}>
              <OrgMark organisation={organisation} />
              <Text style={s.orgName}>{organisation}</Text>
            </View>
          ) : (
            <View style={s.brand}>
              <Logo height={44} />
              <View style={s.pill}>
                <View style={s.limeDot} />
                <Text style={s.pillText}>Employee app</Text>
              </View>
            </View>
          )}
          <View style={s.card}>
            <View style={{ gap: space.xs }}>
              <Text style={s.title}>{title}</Text>
              {lead ? <Text style={s.lead}>{lead}</Text> : null}
            </View>
            {children}
          </View>
          {note ? <Text style={s.note}>{note}</Text> : null}
          {organisation ? (
            <View style={{ alignItems: 'center' }}>
              <Logo height={22} />
            </View>
          ) : null}
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

/** The organisation's logo from the server, or its initials when it has none (or the
 * phone can't load it). */
function OrgMark({ organisation }: { organisation: string }) {
  const { server } = useSession();
  const [failed, setFailed] = useState(false);
  if (server && !failed) {
    return (
      <View style={s.logoTile}>
        <Image
          source={{ uri: `${server}/api/v1/organisation/logo` }}
          style={s.logo}
          resizeMode="contain"
          onError={() => setFailed(true)}
          accessibilityLabel={`${organisation} logo`}
        />
      </View>
    );
  }
  return (
    <View style={s.mark}>
      <Text style={s.markText}>{orgInitials(organisation)}</Text>
    </View>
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
    backgroundColor: GLOW.iris,
  },
  glowLime: {
    position: 'absolute',
    top: 160,
    right: -48,
    width: 224,
    height: 224,
    borderRadius: 112,
    backgroundColor: GLOW.lime,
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
  logoTile: {
    width: 64,
    height: 64,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: colors.line,
    backgroundColor: '#FFFFFF', // logos are made for white, also in dark mode
    padding: 6,
  },
  logo: { width: '100%', height: '100%' },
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
