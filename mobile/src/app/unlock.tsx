/** Fingerprint or Face ID to open a signed-in app, when switched on (design: app.unlock). */

import { useEffect, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { Alert, Button, Icon, styles } from '../components/ui';
import { firstName } from '../lib/format';
import { useSession } from '../lib/session';
import { colors, radius, space } from '../lib/theme';

export default function Unlock() {
  const { unlock, me, organisation, signOut } = useSession();
  const [failed, setFailed] = useState(false);

  const attempt = async () => setFailed(!(await unlock()));

  useEffect(() => {
    void attempt();
    // Ask once on arrival; afterwards only when the button is pressed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <SafeAreaView style={styles.screen}>
      <View style={[styles.content, { flexGrow: 1, justifyContent: 'center', alignItems: 'center' }]}>
        <View style={s.tile}>
          <Icon name="fingerprint" size={44} color={colors.iris} />
        </View>
        <View style={{ alignItems: 'center', gap: 4 }}>
          <Text style={styles.overline}>{(organisation ?? 'Kxmeleon').toUpperCase()}</Text>
          <Text style={styles.h1}>{me ? `Welcome back, ${firstName(me.full_name)}` : 'Welcome back'}</Text>
          <Text style={[styles.bodySm, { textAlign: 'center' }]}>Unlock with your fingerprint or face to continue.</Text>
        </View>
        {failed ? <Alert tone="warning" text="That didn't work. Try again." /> : null}
        <View style={{ alignSelf: 'stretch', gap: space.sm, maxWidth: 420, width: '100%' }}>
          <Button label="Unlock" icon="lock-open" onPress={attempt} />
          <Button variant="ghost" label="Sign out" onPress={signOut} />
        </View>
      </View>
    </SafeAreaView>
  );
}

const s = StyleSheet.create({
  tile: {
    width: 88,
    height: 88,
    borderRadius: radius.lg + 8,
    backgroundColor: colors.irisTint,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
