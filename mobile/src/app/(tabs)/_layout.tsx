/** The bottom tabs: Today, Attendance, Inbox and More, with a count when something is
 * waiting. Chat joins them in Phase 14f. */

import { Tabs } from 'expo-router/js-tabs';
import { useFocusEffect } from 'expo-router';
import { useCallback, useState } from 'react';

import { Icon, type IconName } from '../../components/ui';
import { useSession } from '../../lib/session';
import { colors } from '../../lib/theme';

type Summary = { unread: number; approvals_waiting: number };

function tabIcon(name: IconName) {
  return ({ color }: { color: unknown }) => <Icon name={name} size={24} color={typeof color === 'string' ? color : colors.ink3} />;
}

export default function TabsLayout() {
  const { api } = useSession();
  const [summary, setSummary] = useState<Summary | null>(null);

  useFocusEffect(
    useCallback(() => {
      const load = () => api<Summary>('GET', '/notifications/summary').then(setSummary).catch(() => undefined);
      void load();
      const timer = setInterval(load, 60_000);
      return () => clearInterval(timer);
    }, [api]),
  );

  const waiting = (summary?.unread ?? 0) + (summary?.approvals_waiting ?? 0);
  return (
    <Tabs
      screenOptions={{
        headerShown: false,
        tabBarActiveTintColor: colors.iris,
        tabBarInactiveTintColor: colors.ink3,
        tabBarStyle: { backgroundColor: colors.surface, borderTopColor: colors.line },
        tabBarLabelStyle: { fontSize: 11, fontWeight: '600' },
        tabBarBadgeStyle: { backgroundColor: colors.iris, color: colors.onIris, fontSize: 10 },
      }}
    >
      <Tabs.Screen name="index" options={{ title: 'Today', tabBarIcon: tabIcon('today') }} />
      <Tabs.Screen name="attendance" options={{ title: 'Attendance', tabBarIcon: tabIcon('schedule') }} />
      <Tabs.Screen
        name="inbox"
        options={{ title: 'Inbox', tabBarIcon: tabIcon('inbox'), tabBarBadge: waiting ? waiting : undefined }}
      />
      <Tabs.Screen name="more" options={{ title: 'More', tabBarIcon: tabIcon('grid-view') }} />
    </Tabs>
  );
}
