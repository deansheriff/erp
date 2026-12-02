/** Me (design: app.me): who I'm signed in as, and the way to my settings. The rest of my
 * profile (leave, pay, expenses) joins in Phase 14e. */

import { router } from 'expo-router';
import { StyleSheet, Text, View } from 'react-native';

import { Button, Card, ListRow, Screen, styles } from '../components/ui';
import { initials } from '../lib/format';
import { useSession } from '../lib/session';
import { colors } from '../lib/theme';

export default function Me() {
  const { me, organisation, server, signOut } = useSession();
  return (
    <Screen edges={['bottom']}>
      <Card style={{ alignItems: 'center' }}>
        <View style={s.avatar}>
          <Text style={[styles.h1, { color: colors.iris }]}>{initials(me?.full_name)}</Text>
        </View>
        <View style={{ alignItems: 'center', gap: 2 }}>
          <Text style={styles.h2}>{me?.full_name ?? 'Signed in'}</Text>
          <Text style={styles.muted}>{me?.email}</Text>
          <Text style={styles.muted}>{organisation}</Text>
        </View>
      </Card>
      <View style={{ gap: 10 }}>
        <ListRow icon="history" tone="success" title="My attendance" subtitle="Times, hours and corrections" onPress={() => router.push('/attendance')} />
        <ListRow icon="notifications" tone="iris" title="Notifications" subtitle="Quiet hours" onPress={() => router.push('/notification-settings')} />
        <ListRow icon="lock" tone="info" title="Security" subtitle="Signed-in devices, unlock" onPress={() => router.push('/security')} />
      </View>
      <Button variant="danger" icon="logout" label="Sign out" onPress={signOut} />
      <Text style={[styles.muted, { textAlign: 'center' }]}>Connected to {server?.replace(/^https?:\/\//, '')}</Text>
    </Screen>
  );
}

const s = StyleSheet.create({
  avatar: { width: 72, height: 72, borderRadius: 36, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
});
