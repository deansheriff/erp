/** Request a correction to one of my days (design: app.correction_new): the day, what was
 * missed, the right times and why. The manager approves it, as on the web. */

import { router, useLocalSearchParams } from 'expo-router';
import { useEffect, useMemo, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { dayBadge } from '../components/DayRow';
import { Alert, Badge, Button, Card, Field, Icon, Screen, styles } from '../components/ui';
import { ApiError, messageOf } from '../lib/api';
import type { Day } from '../lib/clock';
import { clockTime, shortDay } from '../lib/format';
import { useSession } from '../lib/session';
import { colors, radius } from '../lib/theme';

type Month = { days: Day[] };
type Missed = 'in' | 'out' | 'wrong';

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const TIME = /^([01]\d|2[0-3]):[0-5]\d$/;

export default function Correction() {
  const { api } = useSession();
  const params = useLocalSearchParams<{ day?: string }>();
  const recent = useMemo(() => {
    const out: string[] = [];
    const d = new Date();
    for (let i = 0; i < 14; i += 1) {
      out.push(iso(d));
      d.setDate(d.getDate() - 1);
    }
    return out;
  }, []);
  const [date, setDate] = useState(params.day && recent.includes(params.day) ? params.day : recent[0]);
  const [days, setDays] = useState<Record<string, Day>>({});
  const [missed, setMissed] = useState<Missed>('out');
  const [clockIn, setClockIn] = useState('');
  const [clockOut, setClockOut] = useState('');
  const [reason, setReason] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);

  useEffect(() => {
    const months = [...new Set([recent[0].slice(0, 7), recent[recent.length - 1].slice(0, 7)])];
    void Promise.all(months.map((m) => api<Month>('GET', `/attendance/days?month=${m}`)))
      .then((r) => setDays(Object.fromEntries(r.flatMap((x) => x.days).map((d) => [d.date, d]))))
      .catch(() => undefined);
  }, [api, recent]);

  const day = days[date];
  // Start from what was recorded, or the shift's times.
  useEffect(() => {
    setClockIn(day?.clock_in ? clockTime(day.clock_in) : day?.shift ? clockTime(day.shift.start) : '');
    setClockOut(day?.clock_out ? clockTime(day.clock_out) : day?.shift ? clockTime(day.shift.end) : '');
    setMissed(day?.clock_in && !day.clock_out ? 'out' : !day?.clock_in ? 'in' : 'wrong');
  }, [day]);

  const submit = async () => {
    const problems: Record<string, string> = {};
    if (!TIME.test(clockIn)) problems.clock_in = 'Enter a time such as 08:00.';
    if (!TIME.test(clockOut)) problems.clock_out = 'Enter a time such as 17:00.';
    if (!reason.trim()) problems.reason = 'Say what happened.';
    setErrors(problems);
    if (Object.keys(problems).length) return;
    setBusy(true);
    try {
      await api('POST', '/attendance/corrections', {
        json: { day: date, clock_in: clockIn, clock_out: clockOut, reason: reason.trim() },
      });
      setSent(true);
      setTimeout(() => router.back(), 1200);
    } catch (e) {
      setErrors(e instanceof ApiError && Object.keys(e.fields).length ? e.fields : { form: messageOf(e) });
    } finally {
      setBusy(false);
    }
  };

  const options: { value: Missed; label: string; icon: 'login' | 'logout' | 'schedule' }[] = [
    { value: 'in', label: 'Missed clock-in', icon: 'login' },
    { value: 'out', label: 'Missed clock-out', icon: 'logout' },
    { value: 'wrong', label: 'Wrong time recorded', icon: 'schedule' },
  ];

  return (
    <Screen edges={['bottom']}>
      <View style={{ gap: 8 }}>
        <Text style={styles.label}>Day</Text>
        <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 8 }}>
          {recent.map((d) => {
            const on = d === date;
            return (
              <Pressable
                key={d}
                accessibilityRole="radio"
                accessibilityState={{ selected: on }}
                onPress={() => setDate(d)}
                style={[s.chip, on ? { backgroundColor: colors.iris } : null]}
              >
                <Text style={[styles.label, { color: on ? colors.onIris : colors.ink, fontWeight: '600' }]}>{shortDay(d)}</Text>
              </Pressable>
            );
          })}
        </ScrollView>
      </View>

      <Card style={{ gap: 12 }}>
        <View style={{ flexDirection: 'row', justifyContent: 'space-between', gap: 8 }}>
          <View style={{ flex: 1 }}>
            <Text style={styles.overline}>DAY TO CORRECT</Text>
            <Text style={styles.h3}>{shortDay(date)}</Text>
            <Text style={styles.muted}>
              {day?.shift ? `${day.shift.name} (${clockTime(day.shift.start)} – ${clockTime(day.shift.end)})` : 'No shift that day'}
            </Text>
          </View>
          {day ? <Badge tone={dayBadge(day)[0]} label={dayBadge(day)[1]} /> : null}
        </View>
        <View style={{ flexDirection: 'row', gap: 8 }}>
          <Recorded label="Clock-in" value={day?.clock_in ? clockTime(day.clock_in) : null} icon="login" />
          <Recorded label="Clock-out" value={day?.clock_out ? clockTime(day.clock_out) : null} icon="logout" />
        </View>
      </Card>

      {day?.pending_correction ? <Alert tone="warning" text="A correction for this day is already waiting for approval." /> : null}

      <View style={{ gap: 8 }} accessibilityRole="radiogroup">
        <Text style={styles.label}>What happened?</Text>
        {options.map((o) => {
          const on = o.value === missed;
          return (
            <Pressable
              key={o.value}
              accessibilityRole="radio"
              accessibilityState={{ selected: on }}
              onPress={() => setMissed(o.value)}
              style={[s.option, on ? { backgroundColor: colors.irisTint } : null]}
            >
              <View style={[s.radio, on ? { backgroundColor: colors.iris } : null]}>{on ? <Icon name="check" size={13} color={colors.onIris} /> : null}</View>
              <Text style={[styles.label, { flex: 1, fontWeight: on ? '600' : '500' }]}>{o.label}</Text>
              <Icon name={o.icon} size={18} color={colors.ink3} />
            </Pressable>
          );
        })}
      </View>

      <View style={{ flexDirection: 'row', gap: 12 }}>
        <View style={{ flex: 1 }}>
          <Field label="Clock-in" value={clockIn} onChangeText={setClockIn} placeholder="08:00" keyboardType="numbers-and-punctuation" maxLength={5} error={errors.clock_in} />
        </View>
        <View style={{ flex: 1 }}>
          <Field
            label="Clock-out"
            value={clockOut}
            onChangeText={setClockOut}
            placeholder="17:00"
            keyboardType="numbers-and-punctuation"
            maxLength={5}
            error={errors.clock_out}
            hint="Earlier than the clock-in means the next day."
          />
        </View>
      </View>
      <Field label="Reason" value={reason} onChangeText={setReason} multiline maxLength={2000} placeholder="Say why the clocking was missed or wrong." error={errors.reason} />

      <View style={[s.note]}>
        <Icon name="verified-user" size={20} color={colors.infoText} />
        <Text style={[styles.bodySm, { flex: 1 }]}>Your manager approves corrections. Once approved, your timesheet is updated.</Text>
      </View>

      {errors.form || errors.work_date || errors.day ? <Alert text={errors.form ?? errors.work_date ?? errors.day} /> : null}
      {sent ? <Alert tone="success" text="Correction sent for approval." /> : null}
      <Button icon="send" label="Send request" onPress={submit} busy={busy} disabled={sent} />
    </Screen>
  );
}

function Recorded({ label, value, icon }: { label: string; value: string | null; icon: 'login' | 'logout' }) {
  const missing = value === null;
  return (
    <View style={[s.recorded, missing ? { backgroundColor: colors.dangerBg } : null]}>
      <Icon name={icon} size={16} color={missing ? colors.dangerText : colors.successText} />
      <View>
        <Text style={[styles.overline, missing ? { color: colors.dangerText } : null]}>{label.toUpperCase()}</Text>
        <Text style={[styles.label, { fontWeight: '600', color: missing ? colors.dangerText : colors.ink }]}>{value ?? '— Missing'}</Text>
      </View>
    </View>
  );
}

const s = StyleSheet.create({
  chip: { height: 40, paddingHorizontal: 14, borderRadius: radius.pill, backgroundColor: colors.surface, justifyContent: 'center' },
  option: { flexDirection: 'row', alignItems: 'center', gap: 12, minHeight: 48, paddingHorizontal: 14, borderRadius: radius.md, backgroundColor: colors.surface },
  radio: { width: 20, height: 20, borderRadius: 10, backgroundColor: colors.sunken, alignItems: 'center', justifyContent: 'center' },
  recorded: { flex: 1, flexDirection: 'row', alignItems: 'center', gap: 8, padding: 8, borderRadius: 10, backgroundColor: colors.sunken },
  note: { flexDirection: 'row', gap: 10, padding: 14, borderRadius: radius.md, backgroundColor: colors.infoBg },
});
