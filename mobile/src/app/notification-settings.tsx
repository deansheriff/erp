/** Notifications (design: app.notification_settings): quiet hours, off by default. During
 * them nothing is pushed to the phone; notifications still wait in the inbox. */

import { useEffect, useState } from 'react';
import { StyleSheet, Switch, Text, View } from 'react-native';

import { Alert, Button, Card, Field, Icon, Loading, Screen, styles } from '../components/ui';
import { ApiError, messageOf } from '../lib/api';
import { useSession } from '../lib/session';
import { colors, radius } from '../lib/theme';
import { useApi } from '../lib/useApi';

type Quiet = { quiet_enabled: boolean; quiet_start: string; quiet_end: string };

export default function NotificationSettings() {
  const { api } = useSession();
  const { data, error, loading } = useApi<Quiet>('/me/notification-settings');
  const [form, setForm] = useState<Quiet>({ quiet_enabled: false, quiet_start: '', quiet_end: '' });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (data) setForm(data);
  }, [data]);

  const save = async () => {
    setBusy(true);
    setSaved(false);
    setErrors({});
    try {
      await api('PUT', '/me/notification-settings', { json: form });
      setSaved(true);
    } catch (e) {
      setErrors(e instanceof ApiError && Object.keys(e.fields).length ? e.fields : { form: messageOf(e) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen edges={['bottom']}>
      {error ? <Alert text={error} /> : null}
      {loading ? <Loading /> : null}
      <Card>
        <View style={s.row}>
          <View style={s.tile}>
            <Icon name="bedtime" color={colors.iris} />
          </View>
          <View style={{ flex: 1 }}>
            <Text style={[styles.label, { fontWeight: '600' }]}>Quiet hours</Text>
            <Text style={styles.muted}>No pushes to this phone during these hours. They wait in your inbox.</Text>
          </View>
          <Switch
            value={form.quiet_enabled}
            onValueChange={(on) => setForm({ ...form, quiet_enabled: on, quiet_start: form.quiet_start || '20:00', quiet_end: form.quiet_end || '07:00' })}
            trackColor={{ true: colors.iris, false: colors.line }}
            thumbColor={colors.surface}
            accessibilityLabel="Quiet hours"
          />
        </View>
        {form.quiet_enabled ? (
          <View style={{ flexDirection: 'row', gap: 12 }}>
            <View style={{ flex: 1 }}>
              <Field label="From" value={form.quiet_start} onChangeText={(v) => setForm({ ...form, quiet_start: v })} placeholder="20:00" maxLength={5} keyboardType="numbers-and-punctuation" error={errors.quiet_start} />
            </View>
            <View style={{ flex: 1 }}>
              <Field label="Until" value={form.quiet_end} onChangeText={(v) => setForm({ ...form, quiet_end: v })} placeholder="07:00" maxLength={5} keyboardType="numbers-and-punctuation" error={errors.quiet_end} />
            </View>
          </View>
        ) : null}
      </Card>
      <Text style={styles.muted}>
        You're told about messages and mentions, approvals waiting for you, decisions on your requests, announcements and clock-in reminders. A notification says who and what, never the message itself.
      </Text>
      {errors.form ? <Alert text={errors.form} /> : null}
      {saved ? <Alert tone="success" text="Saved." /> : null}
      <Button label="Save" onPress={save} busy={busy} />
    </Screen>
  );
}

const s = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  tile: { width: 40, height: 40, borderRadius: radius.md, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
});
