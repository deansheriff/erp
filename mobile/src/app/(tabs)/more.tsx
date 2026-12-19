/** More (design: app.more): me, the rest of the app, settings and sign out. */

import Constants from 'expo-constants';
import * as LocalAuthentication from 'expo-local-authentication';
import { router, useFocusEffect } from 'expo-router';
import { useCallback, useEffect, useState } from 'react';
import { Pressable, StyleSheet, Switch, Text, View } from 'react-native';

import { Logo } from '../../components/Logo';
import { Badge, Icon, ListRow, PageHeader, Screen, styles } from '../../components/ui';
import { initials } from '../../lib/format';
import { useSession } from '../../lib/session';
import { colors, radius, shadow } from '../../lib/theme';

export default function More() {
  const { me, organisation, server, api, biometric, setBiometric, signOut } = useSession();
  const [toAck, setToAck] = useState(0);
  const [waiting, setWaiting] = useState(0);
  const [agents, setAgents] = useState<{ can_give: boolean; waiting: number } | null>(null);
  const [canBiometric, setCanBiometric] = useState(false);

  useFocusEffect(
    useCallback(() => {
      void api<{ to_acknowledge: number }>('GET', '/announcements?tab=to_acknowledge').then((f) => setToAck(f.to_acknowledge)).catch(() => undefined);
      void api<{ approvals_waiting: number }>('GET', '/notifications/summary').then((s) => setWaiting(s.approvals_waiting)).catch(() => undefined);
      void api<{ can_give: boolean; waiting: number }>('GET', '/agents/summary').then(setAgents).catch(() => undefined);
    }, [api]),
  );

  useEffect(() => {
    void (async () => setCanBiometric((await LocalAuthentication.hasHardwareAsync()) && (await LocalAuthentication.isEnrolledAsync())))();
  }, []);

  const toggleBiometric = async (on: boolean) => {
    if (on) {
      const check = await LocalAuthentication.authenticateAsync({ promptMessage: 'Confirm to turn on unlock' });
      if (!check.success) return;
    }
    await setBiometric(on);
  };

  return (
    <Screen>
      <PageHeader overline={organisation} title="More" />
      <Pressable accessibilityRole="button" onPress={() => router.push('/me')} style={s.profile}>
        <View style={s.avatar}>
          <Text style={[styles.h3, { color: colors.iris }]}>{initials(me?.full_name)}</Text>
        </View>
        <View style={{ flex: 1, minWidth: 0 }}>
          <Text style={styles.h3} numberOfLines={1}>
            {me?.full_name ?? 'Me'}
          </Text>
          <Text style={styles.muted} numberOfLines={1}>
            {me?.email}
          </Text>
        </View>
        <Icon name="chevron-right" size={20} color={colors.ink3} />
      </Pressable>

      <Group title="Work">
        <ListRow icon="campaign" tone="warning" title="Announcements" badge={toAck ? <Badge tone="warning" label={`${toAck} to acknowledge`} /> : undefined} onPress={() => router.push('/announcements')} />
        <ListRow icon="groups" tone="info" title="Team today" onPress={() => router.push('/team')} />
        <ListRow icon="fact-check" tone="iris" title="Approvals" badge={waiting ? <Badge tone="danger" label={`${waiting}`} /> : undefined} onPress={() => router.push('/approvals')} />
        {agents?.can_give ? (
          <ListRow icon="smart-toy" tone="iris" title="Tasks" subtitle="Work given to AI agents" badge={agents.waiting ? <Badge tone="warning" label={`${agents.waiting} waiting`} /> : undefined} onPress={() => router.push('/tasks')} />
        ) : null}
      </Group>

      <Group title="My HR">
        <ListRow icon="beach-access" tone="info" title="Leave" subtitle="Balances and requests" onPress={() => router.push('/leave')} />
        <ListRow icon="receipt" tone="success" title="Payslips" subtitle="By month, and tax certificates" onPress={() => router.push('/payslips')} />
        <ListRow icon="receipt-long" tone="warning" title="Expenses" subtitle="Claims and their status" onPress={() => router.push('/expenses')} />
        <ListRow icon="people" tone="iris" title="People" subtitle="Find a colleague" onPress={() => router.push('/people')} />
        <ListRow icon="work-outline" tone="info" title="Jobs" subtitle="Open roles and your applications" onPress={() => router.push('/jobs')} />
        <ListRow icon="auto-awesome" tone="success" title="Ask about a policy" subtitle="Answers from HR's policy documents" onPress={() => router.push('/assistant')} />
      </Group>

      <Group title="Settings">
        <ListRow icon="notifications" tone="iris" title="Notifications" subtitle="Quiet hours" onPress={() => router.push('/notification-settings')} />
        <ListRow icon="lock" tone="info" title="Security" subtitle="Signed-in devices" onPress={() => router.push('/security')} />
        {canBiometric ? (
          <View style={s.toggle}>
            <View style={[s.tile]}>
              <Icon name="fingerprint" color={colors.iris} />
            </View>
            <Text style={[styles.label, { flex: 1, fontWeight: '600' }]}>Unlock with fingerprint or face</Text>
            <Switch value={biometric} onValueChange={(on) => void toggleBiometric(on)} trackColor={{ true: colors.iris, false: colors.line }} thumbColor="#FFFFFF" accessibilityLabel="Unlock with fingerprint or face" />
          </View>
        ) : null}
      </Group>

      <Pressable accessibilityRole="button" onPress={signOut} style={s.signOut}>
        <Icon name="logout" color={colors.dangerText} />
        <Text style={[styles.label, { color: colors.dangerText, fontWeight: '600' }]}>Sign out</Text>
      </Pressable>
      <View style={{ alignItems: 'center', gap: 6, paddingTop: 8 }}>
        <Logo height={24} />
        <Text style={[styles.muted, { textAlign: 'center', fontSize: 12 }]}>
          Connected to {server?.replace(/^https?:\/\//, '')} · version {Constants.expoConfig?.version ?? ''}
        </Text>
      </View>
    </Screen>
  );
}

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <View style={{ gap: 8 }}>
      <Text style={styles.overline}>{title.toUpperCase()}</Text>
      {children}
    </View>
  );
}

const s = StyleSheet.create({
  profile: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 16, borderRadius: radius.lg, backgroundColor: colors.surface, ...shadow },
  avatar: { width: 48, height: 48, borderRadius: 24, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
  tile: { width: 40, height: 40, borderRadius: radius.md, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
  toggle: { flexDirection: 'row', alignItems: 'center', gap: 14, padding: 14, borderRadius: radius.md, backgroundColor: colors.surface, ...shadow },
  signOut: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8, height: 48, borderRadius: radius.md, backgroundColor: colors.dangerBg },
});
