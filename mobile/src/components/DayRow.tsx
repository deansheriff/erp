/** One work day in a list (designs: app.clock "This week", app.attendance_history): the
 * date tile, in and out times, hours, and what the day was. */

import { StyleSheet, Text, View } from 'react-native';

import type { Day } from '../lib/clock';
import { clockTime, minutes } from '../lib/format';
import { colors, radius, type Tone } from '../lib/theme';
import { Badge, styles } from './ui';

const WEEKDAYS = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'];

/** The web app's labels for a day's status (attendance/routes_web.py STATUSES). */
export const STATUS: Record<string, [Tone, string]> = {
  off: ['neutral', 'Off'],
  holiday: ['info', 'Public holiday'],
  on_leave: ['neutral', 'On leave'],
  upcoming: ['neutral', 'Not started'],
  not_in: ['warning', 'Not in yet'],
  absent: ['danger', 'Absent'],
  working: ['success', 'Working'],
  done: ['success', 'Done'],
  missing_clock_out: ['danger', 'Missing clock-out'],
};

export function dayBadge(d: Day): [Tone, string] {
  if (d.status === 'done' && d.shift && !d.late_minutes && !d.early_minutes) return ['success', 'On time'];
  if (d.status === 'done' && !d.shift) return ['neutral', 'No shift'];
  if (d.late_minutes) return ['warning', `Late ${minutes(d.late_minutes)}`];
  if (d.early_minutes) return ['warning', `Left ${minutes(d.early_minutes)} early`];
  const [tone, label] = STATUS[d.status] ?? ['neutral', d.status];
  if (d.status === 'on_leave' && d.leave) return [tone, `${label}: ${d.leave}`];
  if (d.status === 'holiday' && d.holiday) return [tone, d.holiday];
  return [tone, label];
}

function times(d: Day): string {
  if (!d.clock_in) {
    return d.shift ? `Scheduled ${clockTime(d.shift.start)} – ${clockTime(d.shift.end)}` : 'No shift';
  }
  const out = d.clock_out ? clockTime(d.clock_out) : d.status === 'working' ? 'Running' : '—';
  return `In ${clockTime(d.clock_in)} · Out ${out}`;
}

function detail(d: Day): { text: string; danger?: boolean } {
  if (d.status === 'missing_clock_out') return { text: 'No clock-out recorded', danger: true };
  if (d.status === 'working' && d.shift) return { text: `Shift ends at ${clockTime(d.shift.end)}` };
  if (d.worked_minutes) return { text: `Worked ${minutes(d.worked_minutes)}` };
  if (d.shift) return { text: d.shift.name };
  return { text: '' };
}

export function DayRow({ day, today = false }: { day: Day; today?: boolean }) {
  const [y, m, dd] = day.date.split('-').map(Number);
  const weekday = WEEKDAYS[new Date(y, m - 1, dd).getDay()];
  const [tone, label] = dayBadge(day);
  const info = detail(day);
  return (
    <View style={[s.row, today ? { backgroundColor: colors.irisTint } : null]}>
      <View style={[s.tile, today ? { backgroundColor: colors.iris } : null]}>
        <Text style={[s.weekday, today ? { color: colors.onIris } : null]}>{weekday}</Text>
        <Text style={[s.date, today ? { color: colors.onIris } : null]}>{dd}</Text>
      </View>
      <View style={{ flex: 1, minWidth: 0, gap: 2 }}>
        <Text style={[styles.label, { fontWeight: '600' }]} numberOfLines={1}>
          {times(day)}
        </Text>
        {info.text ? (
          <Text style={[styles.muted, info.danger ? { color: colors.dangerText } : null]} numberOfLines={1}>
            {info.text}
          </Text>
        ) : null}
        <View style={s.marks}>
          {day.offline_in || day.offline_out ? (
            <Badge
              tone="info"
              icon="wifi-off"
              label={day.offline_in && day.offline_out ? 'Recorded offline' : day.offline_in ? 'Clock-in offline' : 'Clock-out offline'}
            />
          ) : null}
          {day.corrected ? <Badge icon="edit" label="Corrected" /> : null}
          {day.pending_correction ? <Badge tone="warning" label="Correction waiting" /> : null}
          {day.overtime ? (
            <Badge
              tone={day.overtime.status === 'approved' ? 'success' : day.overtime.status === 'pending' ? 'info' : 'neutral'}
              label={`Overtime ${minutes(day.overtime.minutes)}`}
            />
          ) : null}
        </View>
      </View>
      <Badge tone={tone} label={label} />
    </View>
  );
}

const s = StyleSheet.create({
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    padding: 14,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
  },
  tile: {
    width: 40,
    height: 40,
    borderRadius: radius.md,
    backgroundColor: colors.sunken,
    alignItems: 'center',
    justifyContent: 'center',
  },
  weekday: { fontSize: 10, lineHeight: 12, fontWeight: '600', color: colors.ink3 },
  date: { fontSize: 14, lineHeight: 18, fontWeight: '700', color: colors.ink },
  marks: { flexDirection: 'row', flexWrap: 'wrap', gap: 4 },
});
