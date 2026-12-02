/** The bottom tabs: Today, Attendance, Chat, Inbox and More, with a count when something
 * is waiting. Chat's count follows the chat socket. */

import { Tabs } from 'expo-router/js-tabs';
import { useFocusEffect } from 'expo-router';
import { useCallback, useState } from 'react';

import { Icon, type IconName } from '../../components/ui';
import { useChatNotices, type Conversation } from '../../lib/chat';
import { useSession } from '../../lib/session';
import { colors } from '../../lib/theme';

type Summary = { unread: number; approvals_waiting: number };

function tabIcon(name: IconName) {
  return ({ color }: { color: unknown }) => <Icon name={name} size={24} color={typeof color === 'string' ? color : colors.ink3} />;
}

export default function TabsLayout() {
  const { api } = useSession();
  const [summary, setSummary] = useState<Summary | null>(null);
  const [chats, setChats] = useState(0);

  const loadChats = useCallback(
    () =>
      api<{ conversations: Conversation[] }>('GET', '/chat')
        .then((r) => setChats(r.conversations.filter((c) => c.unread > 0).length))
        .catch(() => undefined),
    [api],
  );

  useFocusEffect(
    useCallback(() => {
      const load = () => {
        void api<Summary>('GET', '/notifications/summary').then(setSummary).catch(() => undefined);
        void loadChats();
      };
      load();
      const timer = setInterval(load, 60_000);
      return () => clearInterval(timer);
    }, [api, loadChats]),
  );
  useChatNotices((n) => {
    if (n.type === 'message' || n.type === 'read') void loadChats();
  });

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
      <Tabs.Screen name="chat" options={{ title: 'Chat', tabBarIcon: tabIcon('forum'), tabBarBadge: chats ? chats : undefined }} />
      <Tabs.Screen name="inbox" options={{ title: 'Inbox', tabBarIcon: tabIcon('inbox'), tabBarBadge: waiting ? waiting : undefined }} />
      <Tabs.Screen name="more" options={{ title: 'More', tabBarIcon: tabIcon('grid-view') }} />
    </Tabs>
  );
}
