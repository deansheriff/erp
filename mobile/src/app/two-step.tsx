/** The authenticator code, as on the web (design: app.two_step). */

import { useRef, useState, type ComponentRef } from 'react';
import { Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { Alert, Button, Field, Icon, styles } from '../components/ui';
import { messageOf } from '../lib/api';
import { useSession } from '../lib/session';
import { colors, radius, space, type } from '../lib/theme';

const DIGITS = 6;

export default function TwoStep() {
  const { verifyTwoStep, signOut } = useSession();
  const [code, setCode] = useState('');
  const [recovery, setRecovery] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const input = useRef<ComponentRef<typeof TextInput>>(null);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await verifyTwoStep(code.trim(), recovery);
    } catch (e) {
      setError(messageOf(e));
      setBusy(false);
    }
  };

  return (
    <SafeAreaView style={styles.screen}>
      <View style={[styles.content, { flexGrow: 1, justifyContent: 'center', maxWidth: 420, width: '100%', alignSelf: 'center' }]}>
        <View style={{ alignItems: 'center', gap: 6 }}>
          <View style={s.shield}>
            <Icon name="verified-user" size={32} color={colors.iris} />
            <View style={s.check}>
              <Icon name="check" size={14} color={colors.ink} />
            </View>
          </View>
          <Text style={[styles.h1, { marginTop: space.md }]}>{recovery ? 'Use a recovery code' : 'Enter your code'}</Text>
          <Text style={[styles.bodySm, { textAlign: 'center', maxWidth: 290 }]}>
            {recovery
              ? 'Type one of the recovery codes you saved when you set up two-step verification.'
              : 'Open your authenticator app and type the 6-digit code for Kxmeleon.'}
          </Text>
        </View>

        <View style={[styles.card, { padding: space.md }]}>
          {recovery ? (
            <Field label="Recovery code" value={code} onChangeText={setCode} autoCapitalize="none" autoCorrect={false} />
          ) : (
            <Pressable accessibilityLabel="6-digit code" onPress={() => input.current?.focus()} style={s.boxes}>
              {Array.from({ length: DIGITS }, (_, i) => {
                const active = i === code.length;
                return (
                  <View key={i} style={[s.box, active ? s.boxActive : null, i === 3 ? { marginLeft: 12 } : null]}>
                    {code[i] ? <Text style={s.digit}>{code[i]}</Text> : <View style={s.dot} />}
                  </View>
                );
              })}
              <TextInput
                ref={input}
                value={code}
                onChangeText={(t) => setCode(t.replace(/\D/g, '').slice(0, DIGITS))}
                keyboardType="number-pad"
                textContentType="oneTimeCode"
                autoComplete="one-time-code"
                autoFocus
                maxLength={DIGITS}
                style={s.hidden}
                accessibilityLabel="6-digit authentication code"
              />
            </Pressable>
          )}
        </View>

        {error ? <Alert text={error} /> : null}
        <View style={{ gap: space.sm }}>
          <Button
            label="Verify"
            icon="arrow-forward"
            onPress={submit}
            busy={busy}
            disabled={recovery ? !code.trim() : code.length !== DIGITS}
          />
          <Button
            variant="ghost"
            label={recovery ? 'Use my authenticator app' : 'Use a recovery code instead'}
            onPress={() => {
              setRecovery(!recovery);
              setCode('');
              setError(null);
            }}
          />
          <Button variant="ghost" label="Cancel and sign in again" onPress={signOut} />
        </View>
      </View>
    </SafeAreaView>
  );
}

const s = StyleSheet.create({
  shield: {
    width: 64,
    height: 64,
    borderRadius: radius.lg,
    backgroundColor: colors.irisTint,
    alignItems: 'center',
    justifyContent: 'center',
  },
  check: {
    position: 'absolute',
    right: -4,
    bottom: -4,
    width: 24,
    height: 24,
    borderRadius: 12,
    backgroundColor: colors.lime,
    alignItems: 'center',
    justifyContent: 'center',
  },
  boxes: { flexDirection: 'row', justifyContent: 'center', gap: 8 },
  box: {
    width: 44,
    height: 56,
    borderRadius: radius.md,
    backgroundColor: colors.sunken,
    alignItems: 'center',
    justifyContent: 'center',
  },
  boxActive: { backgroundColor: colors.irisTint, borderWidth: 2, borderColor: colors.iris },
  digit: { ...type.h1, color: colors.ink },
  dot: { width: 8, height: 8, borderRadius: 4, backgroundColor: 'rgba(139,139,166,0.5)' },
  hidden: { position: 'absolute', opacity: 0, width: 1, height: 1 },
});
