/** Request leave (design: app.leave_new): the type, the dates (half days at either end),
 * the days it uses as you choose, and a note. */

import { router } from 'expo-router';
import { useEffect, useState } from 'react';
import { Pressable, StyleSheet, Switch, Text, View } from 'react-native';

import { DateField } from '../../components/DateField';
import { Alert, Button, Card, Field, Icon, Loading, Screen, styles } from '../../components/ui';
import { ApiError, messageOf } from '../../lib/api';
import { shortDay } from '../../lib/format';
import { dayCount, type MyLeave } from '../../lib/leave';
import { useSession } from '../../lib/session';
import { colors, radius } from '../../lib/theme';
import { useApi } from '../../lib/useApi';

type Preview = {
  days: string;
  has_balance: boolean;
  available: string;
  after: string;
  holidays: { date: string; name: string }[];
  certificate_needed: boolean;
};

export default function RequestLeave() {
  const { api } = useSession();
  const { data, error, loading } = useApi<MyLeave>('/leave');
  const [typeId, setTypeId] = useState('');
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [startHalf, setStartHalf] = useState(false);
  const [endHalf, setEndHalf] = useState(false);
  const [reason, setReason] = useState('');
  const [preview, setPreview] = useState<Preview | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const last = end || start;
  useEffect(() => {
    if (!typeId || !start) {
      setPreview(null);
      return;
    }
    let live = true;
    api<Preview>('POST', '/leave/preview', {
      json: { leave_type_id: typeId, start, end: last, start_half: startHalf, end_half: start !== last && endHalf },
    })
      .then((p) => {
        if (live) {
          setPreview(p);
          setErrors({});
        }
      })
      .catch((e) => {
        if (live) {
          setPreview(null);
          setErrors(e instanceof ApiError && Object.keys(e.fields).length ? e.fields : { form: messageOf(e) });
        }
      });
    return () => {
      live = false;
    };
  }, [api, typeId, start, last, startHalf, endHalf]);

  const send = async () => {
    setBusy(true);
    try {
      await api('POST', '/leave', {
        json: { leave_type_id: typeId, start, end: last, start_half: startHalf, end_half: start !== last && endHalf, reason },
      });
      router.back();
    } catch (e) {
      setErrors(e instanceof ApiError && Object.keys(e.fields).length ? e.fields : { form: messageOf(e) });
    } finally {
      setBusy(false);
    }
  };

  if (loading) return <Loading />;
  const balance = data?.balances.find((b) => b.type_id === typeId);
  const today = new Date();
  const todayIso = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;

  return (
    <Screen edges={['bottom']}>
      {error ? <Alert text={error} /> : null}
      <View style={{ gap: 8 }}>
        <Text style={styles.label}>Type of leave</Text>
        <View style={s.chips}>
          {(data?.types ?? []).map((t) => {
            const on = t.id === typeId;
            const left = data?.balances.find((b) => b.type_id === t.id);
            return (
              <Pressable
                key={t.id}
                accessibilityRole="radio"
                accessibilityState={{ selected: on }}
                onPress={() => setTypeId(t.id)}
                style={[s.chip, on ? { backgroundColor: colors.irisTint, borderColor: colors.iris } : null]}
              >
                <Text style={[styles.label, { color: on ? colors.iris : colors.ink, fontWeight: '600' }]}>{t.name}</Text>
                <Text style={[styles.muted, { fontSize: 12 }]}>
                  {t.has_balance && left ? `${left.available} days left` : t.paid ? 'Paid' : 'Unpaid'}
                </Text>
              </Pressable>
            );
          })}
        </View>
        {errors.leave_type_id ? <Text style={styles.error}>{errors.leave_type_id}</Text> : null}
      </View>

      <View style={{ flexDirection: 'row', gap: 12 }}>
        <View style={{ flex: 1 }}>
          <DateField
            label="First day"
            value={start}
            onChange={(v) => {
              setStart(v);
              if (end && end < v) setEnd(v);
            }}
            minimum={todayIso}
            error={errors.start ?? errors.start_date}
          />
        </View>
        <View style={{ flex: 1 }}>
          <DateField label="Last day" value={last} onChange={setEnd} minimum={start || todayIso} error={errors.end ?? errors.end_date} />
        </View>
      </View>
      <Card style={{ gap: 10, padding: 14 }}>
        <Half label={start && start === last ? 'Half a day only' : 'Start after midday on the first day'} value={startHalf} onChange={setStartHalf} />
        {start && start !== last ? <Half label="Finish at midday on the last day" value={endHalf} onChange={setEndHalf} /> : null}
      </Card>

      {preview ? (
        <View style={s.summary}>
          <View style={{ flexDirection: 'row', alignItems: 'baseline', gap: 6 }}>
            <Text style={s.days}>{preview.days}</Text>
            <Text style={styles.bodySm}>{Number(preview.days) === 1 ? 'day' : 'days'} of {balance?.type ?? 'leave'}</Text>
          </View>
          {preview.has_balance ? (
            <Text style={styles.bodySm}>
              {preview.available} available · {preview.after} left after this
            </Text>
          ) : null}
          {preview.holidays.map((h) => (
            <Text key={h.date} style={styles.muted}>
              {shortDay(h.date)} is {h.name} and isn't counted.
            </Text>
          ))}
          {preview.certificate_needed ? (
            <View style={styles.row}>
              <Icon name="medical-services" size={16} color={colors.warningText} />
              <Text style={[styles.bodySm, { color: colors.warningText, flex: 1 }]}>This needs a sick note. You can add a photo of it after sending.</Text>
            </View>
          ) : null}
        </View>
      ) : null}

      <Field label="Note (optional)" value={reason} onChangeText={setReason} multiline maxLength={2000} placeholder="Anything your manager should know." error={errors.reason} />
      <Text style={styles.muted}>{data?.manager ? `It goes to ${data.manager} for approval.` : 'It goes to HR for approval.'}</Text>
      {errors.form ? <Alert text={errors.form} /> : null}
      <Button icon="send" label={preview ? `Send request for ${dayCount(preview.days)}` : 'Send request'} onPress={send} busy={busy} disabled={!typeId || !start || !preview} />
    </Screen>
  );
}

function Half({ label, value, onChange }: { label: string; value: boolean; onChange: (v: boolean) => void }) {
  return (
    <View style={styles.row}>
      <Text style={[styles.label, { flex: 1 }]}>{label}</Text>
      <Switch value={value} onValueChange={onChange} trackColor={{ true: colors.iris, false: colors.line }} thumbColor={colors.surface} accessibilityLabel={label} />
    </View>
  );
}

const s = StyleSheet.create({
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: { paddingHorizontal: 14, paddingVertical: 8, borderRadius: radius.md, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface },
  summary: { padding: 16, borderRadius: radius.md, backgroundColor: colors.irisTint, gap: 4 },
  days: { fontSize: 30, lineHeight: 36, fontWeight: '700', color: colors.iris },
});
