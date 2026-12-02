/** Security (design: app.security): signed-in devices and sessions, which can be removed,
 * two-step status, and fingerprint or Face ID unlock for this phone. */

import * as LocalAuthentication from 'expo-local-authentication';
import * as Linking from 'expo-linking';
import { useEffect, useState } from 'react';
import { StyleSheet, Switch, Text, View } from 'react-native';

import { Alert, Badge, Button, Card, Icon, Loading, Screen, SectionTitle, styles } from '../components/ui';
import { messageOf } from '../lib/api';
import { ago } from '../lib/format';
import { useSession } from '../lib/session';
import { colors, radius } from '../lib/theme';
import { useApi } from '../lib/useApi';

type Session = { id: string; name: string; kind: string; last_seen_at: string; current: boolean };
type Overview = { two_step_enabled: boolean; sessions: Session[] };

export default function Security() {
  const { api, server, biometric, setBiometric } = useSession();
  const { data, error, refreshing, reload, loading, setData } = useApi<Overview>('/me/sessions');
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [canBiometric, setCanBiometric] = useState(false);

  useEffect(() => {
    void (async () => {
      setCanBiometric((await LocalAuthentication.hasHardwareAsync()) && (await LocalAuthentication.isEnrolledAsync()));
    })();
  }, []);

  const revoke = async (session: Session) => {
    try {
      await api('POST', `/me/sessions/${session.id}/revoke`);
      if (data) setData({ ...data, sessions: data.sessions.filter((s) => s.id !== session.id) });
      setNotice(`${session.name} was signed out.`);
    } catch (e) {
      setProblem(messageOf(e));
    }
  };

  const revokeOthers = async () => {
    try {
      const result = await api<{ revoked: number }>('POST', '/me/sessions/revoke-others');
      setNotice(result.revoked ? `Signed out ${result.revoked} other device${result.revoked === 1 ? '' : 's'}.` : 'No other devices were signed in.');
      await reload();
    } catch (e) {
      setProblem(messageOf(e));
    }
  };

  const toggleBiometric = async (on: boolean) => {
    if (on) {
      const check = await LocalAuthentication.authenticateAsync({ promptMessage: 'Confirm to turn on unlock' });
      if (!check.success) return;
    }
    await setBiometric(on);
  };

  return (
    <Screen edges={['bottom']} onRefresh={reload} refreshing={refreshing}>
      {error ? <Alert text={error} /> : null}
      {problem ? <Alert text={problem} /> : null}
      {notice ? <Alert tone="success" text={notice} /> : null}

      <Card>
        <View style={s.row}>
          <View style={[s.tile, { backgroundColor: colors.irisTint }]}>
            <Icon name="fingerprint" color={colors.iris} />
          </View>
          <View style={{ flex: 1 }}>
            <Text style={[styles.label, { fontWeight: '600' }]}>Unlock with fingerprint or face</Text>
            <Text style={styles.muted}>{canBiometric ? 'Ask for it when the app opens.' : "This phone hasn't got a fingerprint or face set up."}</Text>
          </View>
          <Switch
            value={biometric}
            disabled={!canBiometric}
            onValueChange={(on) => void toggleBiometric(on)}
            trackColor={{ true: colors.iris, false: colors.line }}
            thumbColor={colors.surface}
            accessibilityLabel="Unlock with fingerprint or face"
          />
        </View>
      </Card>

      {loading ? <Loading /> : null}
      {data ? (
        <>
          <Card>
            <View style={s.row}>
              <View style={[s.tile, { backgroundColor: data.two_step_enabled ? colors.successBg : colors.warningBg }]}>
                <Icon name="verified-user" color={data.two_step_enabled ? colors.successText : colors.warningText} />
              </View>
              <View style={{ flex: 1 }}>
                <Text style={[styles.label, { fontWeight: '600' }]}>Two-step verification</Text>
                <Text style={styles.muted}>{data.two_step_enabled ? 'On. You enter a code from your authenticator app.' : 'Off. Set it up on the web.'}</Text>
              </View>
              <Badge tone={data.two_step_enabled ? 'success' : 'warning'} label={data.two_step_enabled ? 'On' : 'Off'} />
            </View>
            <Button variant="ghost" icon="open-in-new" label="Password and two-step on the web" onPress={() => server && void Linking.openURL(`${server}/me/security`)} />
          </Card>

          <View style={{ gap: 10 }}>
            <SectionTitle title="Signed-in devices" count={data.sessions.length} />
            {data.sessions.map((session) => (
              <View key={session.id} style={s.session}>
                <View style={[s.tile, { backgroundColor: session.current ? colors.irisTint : colors.sunken }]}>
                  <Icon name={session.kind === 'mobile' ? 'smartphone' : 'computer'} color={session.current ? colors.iris : colors.ink2} />
                </View>
                <View style={{ flex: 1, minWidth: 0 }}>
                  <Text style={[styles.label, { fontWeight: '600' }]} numberOfLines={1}>
                    {session.name}
                  </Text>
                  <Text style={styles.muted}>{session.current ? 'This phone' : `Last active ${ago(session.last_seen_at)}`}</Text>
                </View>
                {session.current ? (
                  <Badge tone="iris" label="This phone" />
                ) : (
                  <Button variant="danger" label="Sign out" onPress={() => void revoke(session)} />
                )}
              </View>
            ))}
            {data.sessions.length > 1 ? <Button variant="secondary" icon="logout" label="Sign out everywhere else" onPress={revokeOthers} /> : null}
          </View>
        </>
      ) : null}
    </Screen>
  );
}

const s = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  tile: { width: 40, height: 40, borderRadius: radius.md, alignItems: 'center', justifyContent: 'center' },
  session: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 14, borderRadius: radius.md, backgroundColor: colors.surface },
});
