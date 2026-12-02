/** Today's shift and the clock button (design: app.today hero card). */

import { router } from 'expo-router';
import { useNetworkState } from 'expo-network';
import { useEffect, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { useClock } from '../lib/clock';
import { clockTime, minutes } from '../lib/format';
import { colors, radius } from '../lib/theme';
import { dayBadge } from './DayRow';
import { Badge, Button, Card, Icon, styles } from './ui';

export function ClockCard() {
  const { today, clockedIn, queue } = useClock();
  const network = useNetworkState();
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(timer);
  }, []);

  const day = today?.day;
  const offline = network.isConnected === false;
  const elapsed = clockedIn && day?.clock_in ? minutes(Math.floor((now - new Date(day.clock_in).getTime()) / 60_000)) : null;
  const [tone, label] = day ? dayBadge(day) : (['neutral', '…'] as const);

  return (
    <Card>
      <View style={s.head}>
        <View style={styles.row}>
          <View style={s.icon}>
            <Icon name="schedule" size={18} color={colors.infoText} />
          </View>
          <Text style={[styles.label, { fontWeight: '600' }]}>
            {day?.shift ? `${clockTime(day.shift.start)} – ${clockTime(day.shift.end)}` : 'No shift today'}
          </Text>
        </View>
        {today?.branch ? (
          <View style={s.pill}>
            <Text style={[styles.muted, { fontSize: 12 }]}>{today.branch}</Text>
          </View>
        ) : null}
      </View>

      {offline ? (
        <View style={[s.banner, { backgroundColor: colors.infoBg }]}>
          <Icon name="wifi-off" size={20} color={colors.infoText} />
          <Text style={[styles.label, { color: colors.infoText, flex: 1 }]}>
            {today?.offline.allowed ? "Offline: clocking will be sent when you're back online" : 'Offline'}
          </Text>
        </View>
      ) : queue.length ? (
        <View style={[s.banner, { backgroundColor: colors.infoBg }]}>
          <Icon name="cloud-upload" size={20} color={colors.infoText} />
          <Text style={[styles.label, { color: colors.infoText, flex: 1 }]}>Sending what you recorded offline…</Text>
        </View>
      ) : null}

      <View style={s.session}>
        <View style={styles.row}>
          <View style={[s.dot, { backgroundColor: clockedIn ? colors.limeInk : colors.lineStrong }]} />
          <View>
            <Text style={styles.overline}>{clockedIn ? 'CLOCKED IN' : 'TODAY'}</Text>
            <Text style={styles.h3}>
              {clockedIn && day?.clock_in ? clockTime(day.clock_in) : day?.clock_out ? `Out at ${clockTime(day.clock_out)}` : 'Not clocked in'}
            </Text>
          </View>
        </View>
        {elapsed ? (
          <View style={{ alignItems: 'flex-end' }}>
            <Text style={styles.overline}>ELAPSED</Text>
            <Text style={[styles.h3, { color: colors.iris, fontWeight: '700' }]}>{elapsed}</Text>
          </View>
        ) : day ? (
          <Badge tone={tone} label={label} />
        ) : null}
      </View>

      <View style={styles.row}>
        <View style={{ flex: 1 }}>
          <Button label={clockedIn ? 'Clock out' : 'Clock in'} icon="fingerprint" onPress={() => router.push('/clock')} />
        </View>
        <Pressable accessibilityRole="button" accessibilityLabel="My attendance" onPress={() => router.push('/attendance')} style={s.history}>
          <Icon name="history" size={22} color={colors.ink2} />
        </Pressable>
      </View>
    </Card>
  );
}

const s = StyleSheet.create({
  head: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  icon: { width: 32, height: 32, borderRadius: radius.md, backgroundColor: colors.infoBg, alignItems: 'center', justifyContent: 'center' },
  pill: { paddingHorizontal: 10, paddingVertical: 4, borderRadius: radius.pill, backgroundColor: colors.sunken },
  banner: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: 14, paddingVertical: 10, borderRadius: radius.md },
  session: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: colors.sunken,
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderRadius: radius.md,
  },
  dot: { width: 12, height: 12, borderRadius: 6 },
  history: { width: 48, height: 48, borderRadius: radius.md, backgroundColor: colors.sunken, alignItems: 'center', justifyContent: 'center' },
});
