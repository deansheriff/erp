/** My attendance (design: app.attendance_history): today, or a week at a time with its
 * totals and each day's times, "recorded offline" marks included. */

import { router } from 'expo-router';
import { useCallback, useEffect, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { ClockCard } from '../../components/ClockCard';
import { DayRow } from '../../components/DayRow';
import { Alert, Button, Card, Empty, Icon, Loading, PageHeader, Screen, Segments, styles } from '../../components/ui';
import { messageOf } from '../../lib/api';
import type { Day } from '../../lib/clock';
import { minutes } from '../../lib/format';
import { useSession } from '../../lib/session';
import { colors, radius } from '../../lib/theme';

type Month = { month: string; days: Day[]; worked_minutes: number; late_days: number };

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

function mondayOf(date: Date): Date {
  const d = new Date(date.getFullYear(), date.getMonth(), date.getDate());
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  return d;
}

function addDays(date: Date, n: number): Date {
  const d = new Date(date);
  d.setDate(d.getDate() + n);
  return d;
}

function range(monday: Date): string {
  const sunday = addDays(monday, 6);
  const left = monday.getMonth() === sunday.getMonth() ? `${monday.getDate()}` : `${monday.getDate()} ${MONTHS[monday.getMonth()]}`;
  return `${left} – ${sunday.getDate()} ${MONTHS[sunday.getMonth()]} ${sunday.getFullYear()}`;
}

export default function Attendance() {
  const { api, organisation } = useSession();
  const [view, setView] = useState<'today' | 'history'>('history');
  const [monday, setMonday] = useState(() => mondayOf(new Date()));
  const [days, setDays] = useState<Day[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const thisWeek = mondayOf(new Date()).getTime() === monday.getTime();

  const load = useCallback(async () => {
    const sunday = addDays(monday, 6);
    const months = [...new Set([iso(monday).slice(0, 7), iso(sunday).slice(0, 7)])];
    try {
      const results = await Promise.all(months.map((m) => api<Month>('GET', `/attendance/days?month=${m}`)));
      const from = iso(monday);
      const to = iso(sunday);
      setDays(results.flatMap((r) => r.days).filter((d) => d.date >= from && d.date <= to).sort((a, b) => a.date.localeCompare(b.date)));
      setError(null);
    } catch (e) {
      setError(messageOf(e));
    }
  }, [api, monday]);

  useEffect(() => {
    setDays(null);
    void load();
  }, [load]);

  const pull = async () => {
    setRefreshing(true);
    await load();
    setRefreshing(false);
  };

  const worked = days?.reduce((sum, d) => sum + d.worked_minutes, 0) ?? 0;
  const present = days?.filter((d) => d.clock_in).length ?? 0;
  const late = days?.filter((d) => d.late_minutes > 0).length ?? 0;
  const today = iso(new Date());

  return (
    <Screen onRefresh={view === 'history' ? pull : undefined} refreshing={refreshing}>
      <PageHeader overline={organisation} title="Attendance" />
      <Segments
        value={view}
        onChange={setView}
        options={[
          { value: 'today', label: 'Today' },
          { value: 'history', label: 'History' },
        ]}
      />

      {view === 'today' ? (
        <>
          <ClockCard />
          <Button variant="secondary" icon="groups" label="Team today" onPress={() => router.push('/team')} />
        </>
      ) : (
        <>
          <View style={s.weekBar}>
            <View style={styles.row}>
              <RoundButton icon="chevron-left" label="Previous week" onPress={() => setMonday(addDays(monday, -7))} />
              <RoundButton icon="chevron-right" label="Next week" disabled={thisWeek} onPress={() => setMonday(addDays(monday, 7))} />
            </View>
            <View style={{ alignItems: 'center', flex: 1 }}>
              <Text style={styles.h3}>{range(monday)}</Text>
            </View>
            {!thisWeek ? (
              <Pressable accessibilityRole="button" onPress={() => setMonday(mondayOf(new Date()))} style={s.thisWeek}>
                <Text style={[styles.label, { color: colors.iris, fontSize: 12, fontWeight: '600' }]}>This week</Text>
              </Pressable>
            ) : null}
          </View>

          {error ? <Alert text={error} /> : null}
          {!days && !error ? <Loading /> : null}
          {days ? (
            <>
              <Card>
                <View style={s.stats}>
                  <Stat value={`${present}`} unit={present === 1 ? 'day' : 'days'} label="Worked" />
                  <Stat value={minutes(worked)} label="Hours" divider />
                  <Stat value={`${late}`} label={late === 1 ? 'Late day' : 'Late days'} warn={late > 0} divider />
                </View>
              </Card>
              {days.length ? (
                <View style={{ gap: 8 }}>
                  {[...days].reverse().map((d) => (
                    <DayRow key={d.date} day={d} today={d.date === today} />
                  ))}
                </View>
              ) : (
                <Empty icon="event-busy" title="Nothing this week" text="No shifts or clock-ins." />
              )}
            </>
          ) : null}
        </>
      )}

      <Button icon="edit-calendar" variant="secondary" label="Request a correction" onPress={() => router.push('/correction')} />
    </Screen>
  );
}

function Stat({ value, unit, label, warn, divider }: { value: string; unit?: string; label: string; warn?: boolean; divider?: boolean }) {
  return (
    <View style={[s.stat, divider ? { borderLeftWidth: 1, borderLeftColor: colors.line } : null]}>
      <Text style={[s.statValue, warn ? { color: colors.warningText } : null]}>
        {value}
        {unit ? <Text style={styles.muted}> {unit}</Text> : null}
      </Text>
      <Text style={styles.muted}>{label}</Text>
    </View>
  );
}

function RoundButton({ icon, label, onPress, disabled }: { icon: 'chevron-left' | 'chevron-right'; label: string; onPress: () => void; disabled?: boolean }) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled }}
      onPress={disabled ? undefined : onPress}
      style={[s.round, disabled ? { opacity: 0.4 } : null]}
    >
      <Icon name={icon} size={20} color={colors.ink2} />
    </Pressable>
  );
}

const s = StyleSheet.create({
  weekBar: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  round: { width: 44, height: 44, borderRadius: 22, backgroundColor: colors.surface, alignItems: 'center', justifyContent: 'center' },
  thisWeek: { height: 36, paddingHorizontal: 12, borderRadius: radius.pill, backgroundColor: colors.irisTint, justifyContent: 'center' },
  stats: { flexDirection: 'row' },
  stat: { flex: 1, alignItems: 'center', gap: 2 },
  statValue: { fontSize: 24, lineHeight: 32, fontWeight: '700', color: colors.ink },
});
