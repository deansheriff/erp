/** Team today, for managers (design: app.team_today): who's in, late, not in yet or on
 * leave, among the people they can see. */

import { router } from 'expo-router';
import { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { dayBadge } from '../components/DayRow';
import { Alert, Badge, Button, Empty, Loading, Screen, styles } from '../components/ui';
import type { Day } from '../lib/clock';
import { clockTime, initials } from '../lib/format';
import { colors, radius, shadow } from '../lib/theme';
import { useApi } from '../lib/useApi';

type Person = { name: string; position: string | null; day: Day };
type Team = { people: Person[]; date: string; late: number };
type Filter = 'all' | 'in' | 'late' | 'not_in' | 'leave';

const IN = ['working', 'done', 'missing_clock_out'];

function matches(p: Person, f: Filter): boolean {
  if (f === 'all') return true;
  if (f === 'in') return IN.includes(p.day.status);
  if (f === 'late') return p.day.late_minutes > 0;
  if (f === 'not_in') return p.day.status === 'not_in' || p.day.status === 'absent' || p.day.status === 'upcoming';
  return p.day.status === 'on_leave' || p.day.status === 'holiday';
}

export default function TeamToday() {
  const { data, error, refreshing, reload, loading } = useApi<Team>('/attendance/team');
  const [filter, setFilter] = useState<Filter>('all');
  const people = data?.people ?? [];
  const count = (f: Filter) => people.filter((p) => matches(p, f)).length;
  const chips: { value: Filter; label: string; dot?: string }[] = [
    { value: 'all', label: 'All' },
    { value: 'in', label: 'In', dot: colors.successText },
    { value: 'late', label: 'Late', dot: colors.warningText },
    { value: 'not_in', label: 'Not in', dot: colors.ink3 },
    { value: 'leave', label: 'On leave', dot: colors.infoText },
  ];

  return (
    <Screen edges={['bottom']} onRefresh={reload} refreshing={refreshing}>
      {error ? <Alert text={error} /> : null}
      {loading ? <Loading /> : null}
      {data ? (
        <>
          <View style={s.stats}>
            <Stat label="PRESENT" value={count('in')} of={people.length} color={colors.ink} dot={colors.successText} />
            <Stat label="LATE" value={count('late')} color={colors.warningText} dot={colors.warningText} />
            <Stat label="ON LEAVE" value={count('leave')} color={colors.infoText} dot={colors.infoText} />
          </View>
          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 8 }}>
            {chips.map((c) => {
              const on = c.value === filter;
              return (
                <Pressable
                  key={c.value}
                  accessibilityRole="tab"
                  accessibilityState={{ selected: on }}
                  onPress={() => setFilter(c.value)}
                  style={[s.chip, on ? { backgroundColor: colors.iris } : null]}
                >
                  {c.dot && !on ? <View style={[s.dot, { backgroundColor: c.dot }]} /> : null}
                  <Text style={[styles.label, { color: on ? colors.onIris : colors.ink }]}>{c.label}</Text>
                  <Text style={[styles.label, { fontSize: 11, fontWeight: '700', color: on ? colors.onIris : colors.ink3 }]}>{count(c.value)}</Text>
                </Pressable>
              );
            })}
          </ScrollView>
          {people.length ? (
            <View style={{ gap: 10 }}>
              {people.filter((p) => matches(p, filter)).map((p) => (
                <Member key={`${p.name}-${p.day.date}`} person={p} />
              ))}
            </View>
          ) : (
            <Empty icon="groups" title="Nobody to show" text="People you manage appear here when they have a shift, clock in or are on leave today." />
          )}
          <Button variant="secondary" icon="fact-check" label="Corrections and overtime to approve" onPress={() => router.push('/approvals')} />
        </>
      ) : null}
    </Screen>
  );
}

function Stat({ label, value, of, color, dot }: { label: string; value: number; of?: number; color: string; dot: string }) {
  return (
    <View style={s.stat}>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}>
        <Text style={styles.overline}>{label}</Text>
        <View style={[s.dot, { backgroundColor: dot }]} />
      </View>
      <Text style={[s.statValue, { color }]}>
        {value}
        {of !== undefined ? <Text style={styles.muted}>/{of}</Text> : null}
      </Text>
    </View>
  );
}

function Member({ person }: { person: Person }) {
  const d = person.day;
  const [tone, label] = dayBadge(d);
  const pill = IN.includes(d.status) && d.clock_in ? `${d.late_minutes ? 'Late' : 'In'} · ${clockTime(d.clock_in)}` : label;
  const note =
    d.offline_in || d.offline_out
      ? 'Recorded offline'
      : d.leave
        ? `On leave: ${d.leave}`
        : d.shift
          ? `${d.shift.name} · ${clockTime(d.shift.start)} – ${clockTime(d.shift.end)}`
          : null;
  return (
    <View style={s.member}>
      <View style={s.avatar}>
        <Text style={[styles.h3, { color: colors.iris }]}>{initials(person.name)}</Text>
      </View>
      <View style={{ flex: 1, minWidth: 0 }}>
        <Text style={[styles.h3, { fontSize: 15 }]} numberOfLines={1}>
          {person.name}
        </Text>
        <Text style={styles.muted} numberOfLines={1}>
          {person.position ?? 'No position'}
        </Text>
        {note ? (
          <Text style={[styles.muted, { fontSize: 12 }]} numberOfLines={1}>
            {note}
          </Text>
        ) : null}
      </View>
      <Badge tone={d.late_minutes ? 'warning' : tone} label={pill} icon={d.offline_in ? 'wifi-off' : undefined} />
    </View>
  );
}

const s = StyleSheet.create({
  stats: { flexDirection: 'row', gap: 10 },
  stat: { flex: 1, padding: 12, borderRadius: radius.md, backgroundColor: colors.surface, gap: 8, ...shadow },
  statValue: { fontSize: 30, lineHeight: 36, fontWeight: '700' },
  dot: { width: 8, height: 8, borderRadius: 4 },
  chip: { flexDirection: 'row', alignItems: 'center', gap: 6, height: 36, paddingHorizontal: 14, borderRadius: radius.pill, backgroundColor: colors.surface },
  member: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 14, borderRadius: radius.md, backgroundColor: colors.surface, ...shadow },
  avatar: { width: 44, height: 44, borderRadius: 22, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
});
