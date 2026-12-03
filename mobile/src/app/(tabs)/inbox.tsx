/** Inbox (design: app.inbox): notifications newest first, unread marked, filtered by kind;
 * each opens what it's about. Decisions waiting are one tap away. */

import { router } from 'expo-router';
import { useState } from 'react';
import { FlatList, Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { Alert, Badge, Empty, Icon, ListRow, Loading, styles, type IconName } from '../../components/ui';
import { messageOf } from '../../lib/api';
import { ago } from '../../lib/format';
import { appPathFor } from '../../lib/push';
import { useSession } from '../../lib/session';
import { colors, radius, shadow, type Tone } from '../../lib/theme';
import { useApi } from '../../lib/useApi';

type Notification = {
  id: string;
  kind: 'message' | 'approval' | 'decision' | 'announcement' | 'reminder';
  title: string;
  context: string | null;
  link: string | null;
  created_at: string;
  read: boolean;
};
type Filter = 'all' | 'unread' | 'approval' | 'decision' | 'announcement' | 'message' | 'reminder';

const KIND: Record<Notification['kind'], { icon: IconName; tone: Tone; label: string }> = {
  approval: { icon: 'fact-check', tone: 'warning', label: 'Approval' },
  decision: { icon: 'task-alt', tone: 'success', label: 'Decision' },
  announcement: { icon: 'campaign', tone: 'iris', label: 'Announcement' },
  message: { icon: 'chat', tone: 'info', label: 'Chat' },
  reminder: { icon: 'alarm', tone: 'neutral', label: 'Reminder' },
};

const FILTERS: { value: Filter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'unread', label: 'Unread' },
  { value: 'approval', label: 'Approvals' },
  { value: 'decision', label: 'Decisions' },
  { value: 'announcement', label: 'Announcements' },
  { value: 'message', label: 'Messages' },
  { value: 'reminder', label: 'Reminders' },
];

function query(filter: Filter): string {
  if (filter === 'all') return '/notifications';
  if (filter === 'unread') return '/notifications?unread=true';
  return `/notifications?kind=${filter}`;
}

export default function Inbox() {
  const { api, organisation } = useSession();
  const [filter, setFilter] = useState<Filter>('all');
  const list = useApi<{ notifications: Notification[] }>(query(filter));
  const summary = useApi<{ unread: number; approvals_waiting: number }>('/notifications/summary');
  const [error, setError] = useState<string | null>(null);
  const [more, setMore] = useState(true);

  const items = list.data?.notifications ?? [];

  const open = async (n: Notification) => {
    try {
      if (!n.read) {
        await api('POST', `/notifications/${n.id}/read`);
        list.setData({ notifications: items.map((x) => (x.id === n.id ? { ...x, read: true } : x)) });
      }
    } catch (e) {
      setError(messageOf(e));
    }
    const path = appPathFor(n.link);
    if (path && path !== '/inbox') router.push(path as never);
  };

  const readAll = async () => {
    try {
      await api('POST', '/notifications/read-all');
      list.setData({ notifications: items.map((x) => ({ ...x, read: true })) });
      void summary.reload();
    } catch (e) {
      setError(messageOf(e));
    }
  };

  const loadMore = async () => {
    const last = items.at(-1);
    if (!last || !more) return;
    try {
      const sep = query(filter).includes('?') ? '&' : '?';
      const page = await api<{ notifications: Notification[] }>('GET', `${query(filter)}${sep}before=${encodeURIComponent(last.created_at)}`);
      if (!page.notifications.length) setMore(false);
      list.setData({ notifications: [...items, ...page.notifications] });
    } catch {
      setMore(false);
    }
  };

  const today = new Date().toDateString();
  const unread = summary.data?.unread ?? 0;
  const waiting = summary.data?.approvals_waiting ?? 0;

  return (
    <SafeAreaView style={styles.screen} edges={['top']}>
      <FlatList
        data={items}
        keyExtractor={(n) => n.id}
        contentContainerStyle={[styles.content, { gap: 10 }]}
        refreshControl={<RefreshControl refreshing={list.refreshing} onRefresh={() => { void list.reload(); void summary.reload(); setMore(true); }} tintColor={colors.iris} />}
        onEndReached={loadMore}
        onEndReachedThreshold={0.4}
        ListHeaderComponent={
          <View style={{ gap: 14, marginBottom: 4 }}>
            <View style={styles.pageHeader}>
              <View style={{ flex: 1 }}>
                <Text style={styles.overline}>{(organisation ?? 'Kxmeleon').toUpperCase()}</Text>
                <Text style={styles.h1}>Inbox</Text>
              </View>
              {unread ? <Badge tone="iris" label={`${unread} unread`} /> : null}
              <Pressable accessibilityRole="button" onPress={readAll} style={{ minHeight: 44, justifyContent: 'center', paddingLeft: 8 }}>
                <Text style={[styles.label, { color: colors.iris }]}>Mark all read</Text>
              </Pressable>
            </View>
            {waiting ? (
              <ListRow
                icon="fact-check"
                tone="warning"
                title={`${waiting} waiting for your decision`}
                subtitle="Leave, expenses, timesheets and corrections"
                badge={<Badge tone="danger" label="Review" />}
                onPress={() => router.push('/approvals')}
              />
            ) : null}
            <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 8 }}>
              {FILTERS.map((f) => {
                const on = f.value === filter;
                return (
                  <Pressable
                    key={f.value}
                    accessibilityRole="tab"
                    accessibilityState={{ selected: on }}
                    onPress={() => {
                      setFilter(f.value);
                      setMore(true);
                    }}
                    style={[s.chip, on ? { backgroundColor: colors.iris } : null]}
                  >
                    <Text style={[styles.label, { color: on ? colors.onIris : colors.ink2, fontWeight: on ? '600' : '500' }]}>{f.label}</Text>
                  </Pressable>
                );
              })}
            </ScrollView>
            {error || list.error ? <Alert text={error ?? list.error ?? ''} /> : null}
            {list.loading ? <Loading /> : null}
          </View>
        }
        ListEmptyComponent={
          list.loading ? undefined : <Empty icon="inbox" title="Nothing here" text={filter === 'unread' ? "You're all caught up." : 'Notifications will appear here.'} />
        }
        renderItem={({ item, index }) => {
          const k = KIND[item.kind];
          const first = index === 0 || new Date(items[index - 1].created_at).toDateString() !== new Date(item.created_at).toDateString();
          const isToday = new Date(item.created_at).toDateString() === today;
          return (
            <View style={{ gap: 8 }}>
              {first ? <Text style={[styles.overline, { marginTop: index ? 8 : 0 }]}>{isToday ? 'TODAY' : index === 0 || new Date(items[index - 1].created_at).toDateString() === today ? 'EARLIER' : ''}</Text> : null}
              <Pressable accessibilityRole="button" onPress={() => open(item)} style={({ pressed }) => [s.card, item.read ? s.read : null, pressed ? { opacity: 0.9 } : null]}>
                <View style={[s.dot, { backgroundColor: item.read ? 'transparent' : colors.iris }]} />
                <View style={[s.tile, { backgroundColor: item.read ? colors.sunken : undefined }, !item.read ? { backgroundColor: tile(k.tone).bg } : null]}>
                  <Icon name={k.icon} size={22} color={item.read ? colors.ink3 : tile(k.tone).fg} />
                </View>
                <View style={{ flex: 1, minWidth: 0, gap: 2 }}>
                  <View style={{ flexDirection: 'row', justifyContent: 'space-between', gap: 8 }}>
                    <Text style={[styles.h3, { flex: 1, fontWeight: item.read ? '500' : '700' }]} numberOfLines={2}>
                      {item.title}
                    </Text>
                    <Text style={[styles.muted, { fontSize: 12 }]}>{ago(item.created_at)}</Text>
                  </View>
                  {item.context ? (
                    <Text style={styles.bodySm} numberOfLines={2}>
                      {item.context}
                    </Text>
                  ) : null}
                  <View style={{ marginTop: 4 }}>
                    <Badge tone={item.read ? 'neutral' : k.tone} label={k.label} />
                  </View>
                </View>
              </Pressable>
            </View>
          );
        }}
      />
    </SafeAreaView>
  );
}

function tile(tone: Tone): { bg: string; fg: string } {
  return {
    iris: { bg: colors.irisTint, fg: colors.iris },
    warning: { bg: colors.warningBg, fg: colors.warningText },
    success: { bg: colors.successBg, fg: colors.successText },
    info: { bg: colors.infoBg, fg: colors.infoText },
    neutral: { bg: colors.sunken, fg: colors.ink2 },
    danger: { bg: colors.dangerBg, fg: colors.dangerText },
  }[tone];
}

const s = StyleSheet.create({
  chip: { minHeight: 38, paddingHorizontal: 14, borderRadius: radius.pill, backgroundColor: colors.sunken, justifyContent: 'center' },
  card: { flexDirection: 'row', alignItems: 'flex-start', gap: 12, padding: 14, borderRadius: radius.md, backgroundColor: colors.surface, ...shadow },
  read: { backgroundColor: colors.muted, shadowOpacity: 0, elevation: 0 },
  dot: { width: 10, height: 10, borderRadius: 5, marginTop: 15 },
  tile: { width: 40, height: 40, borderRadius: radius.md, alignItems: 'center', justifyContent: 'center' },
});
