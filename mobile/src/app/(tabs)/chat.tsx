/** Chats. Team (design: app.chat_list): channels, groups and direct messages, newest first,
 * with unread counts; updated live from the chat socket. Customers (design:
 * app.customer_chats): what customers write, for staff who may read it. */

import { router, useFocusEffect } from 'expo-router';
import { useCallback, useState } from 'react';
import { FlatList, Pressable, RefreshControl, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { CustomerChats } from '../../components/CustomerChats';
import { Alert, Empty, Icon, Loading, Segments, styles } from '../../components/ui';
import { messageOf } from '../../lib/api';
import { useChatNotices, type Conversation } from '../../lib/chat';
import { LIST_POLL_MS } from '../../lib/conversations';
import { ago, orgInitials } from '../../lib/format';
import { useSession } from '../../lib/session';
import { colors, radius, shadow } from '../../lib/theme';

type Filter = 'all' | 'unread' | 'direct' | 'groups';
type Side = 'team' | 'customers';

export default function Chats() {
  const { api, organisation } = useSession();
  const [rows, setRows] = useState<Conversation[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [filter, setFilter] = useState<Filter>('all');
  const [q, setQ] = useState('');
  const [side, setSide] = useState<Side>('team');
  const [customers, setCustomers] = useState<{ can_read: boolean; waiting: number } | null>(null);

  const load = useCallback(async () => {
    try {
      setRows((await api<{ conversations: Conversation[] }>('GET', '/chat')).conversations);
      setError(null);
    } catch (e) {
      setError(messageOf(e));
    }
  }, [api]);
  // Quietly: a server without customer conversations simply has no Customers side.
  const loadCustomers = useCallback(
    () => api<{ can_read: boolean; waiting: number }>('GET', '/conversations/summary').then(setCustomers).catch(() => undefined),
    [api],
  );

  useFocusEffect(
    useCallback(() => {
      const both = () => {
        void load();
        void loadCustomers();
      };
      both();
      const timer = setInterval(() => void loadCustomers(), LIST_POLL_MS);
      return () => clearInterval(timer);
    }, [load, loadCustomers]),
  );
  useChatNotices((n) => {
    if (n.type === 'message' || n.type === 'read' || n.type === 'changed') void load();
  });

  const needle = q.trim().toLowerCase();
  const shown = (rows ?? []).filter(
    (c) =>
      (filter === 'all' ||
        (filter === 'unread' && c.unread > 0) ||
        (filter === 'direct' && c.kind === 'direct') ||
        (filter === 'groups' && c.kind !== 'direct')) &&
      (!needle || c.title.toLowerCase().includes(needle)),
  );
  const unread = (rows ?? []).filter((c) => c.unread > 0).length;

  const showCustomers = side === 'customers' && !!customers?.can_read;
  const top = (
    <>
      <View style={styles.pageHeader}>
        <View style={{ flex: 1 }}>
          <Text style={styles.overline}>{(organisation ?? 'Kxmeleon').toUpperCase()}</Text>
          <Text style={styles.h1}>Chats</Text>
        </View>
        {showCustomers ? null : (
          <Pressable accessibilityRole="button" accessibilityLabel="New chat" onPress={() => router.push('/chat/new')} style={s.newButton}>
            <Icon name="edit" size={20} color={colors.onIris} />
          </Pressable>
        )}
      </View>
      {customers?.can_read ? (
        <View style={s.sides} accessibilityRole="tablist">
          <SideTab label="Team" count={unread} on={!showCustomers} onPress={() => setSide('team')} />
          <SideTab label="Customers" count={customers.waiting} on={showCustomers} onPress={() => setSide('customers')} />
        </View>
      ) : null}
    </>
  );

  if (showCustomers) {
    return (
      <SafeAreaView style={styles.screen} edges={['top']}>
        <CustomerChats top={top} />
      </SafeAreaView>
    );
  }
  return (
    <SafeAreaView style={styles.screen} edges={['top']}>
      <FlatList
        data={shown}
        keyExtractor={(c) => c.id}
        contentContainerStyle={[styles.content, { gap: 8 }]}
        keyboardShouldPersistTaps="handled"
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={async () => {
              setRefreshing(true);
              await load();
              setRefreshing(false);
            }}
            tintColor={colors.iris}
          />
        }
        ListHeaderComponent={
          <View style={{ gap: 12, marginBottom: 4 }}>
            {top}
            <View style={s.search}>
              <Icon name="search" size={20} color={colors.ink3} />
              <TextInput value={q} onChangeText={setQ} placeholder="Search chats" placeholderTextColor={colors.ink3} style={[styles.body, { flex: 1 }]} accessibilityLabel="Search chats" />
            </View>
            <Segments
              value={filter}
              onChange={setFilter}
              options={[
                { value: 'all', label: 'All' },
                { value: 'unread', label: 'Unread', count: unread || undefined },
                { value: 'direct', label: 'People' },
                { value: 'groups', label: 'Groups' },
              ]}
            />
            {error ? <Alert text={error} /> : null}
            {!rows && !error ? <Loading /> : null}
          </View>
        }
        ListEmptyComponent={rows ? <Empty icon="forum" title="No chats here" text="Start one with the pencil above." /> : undefined}
        renderItem={({ item }) => (
          <Pressable accessibilityRole="button" onPress={() => router.push(`/chat/${item.id}`)} style={({ pressed }) => [s.row, pressed ? { opacity: 0.9 } : null]}>
            <View style={[s.avatar, item.kind === 'direct' ? { borderRadius: 22 } : null, item.kind === 'channel' ? { backgroundColor: colors.limeContainer } : null]}>
              {item.kind === 'channel' ? (
                <Icon name="tag" size={22} color={colors.limeInk} />
              ) : (
                <Text style={[styles.h3, { color: colors.iris, fontSize: 14 }]}>{orgInitials(item.title)}</Text>
              )}
            </View>
            <View style={{ flex: 1, minWidth: 0 }}>
              <View style={{ flexDirection: 'row', gap: 8, alignItems: 'baseline' }}>
                <Text style={[styles.h3, { flex: 1, fontWeight: item.unread ? '700' : '600' }]} numberOfLines={1}>
                  {item.title}
                </Text>
                {item.last_at ? <Text style={[styles.muted, { fontSize: 12 }]}>{ago(item.last_at)}</Text> : null}
              </View>
              <View style={{ flexDirection: 'row', gap: 8, alignItems: 'center' }}>
                <Text style={[styles.muted, { flex: 1, color: item.unread ? colors.ink2 : colors.ink3 }]} numberOfLines={1}>
                  {item.read_only ? 'Read-only · ' : ''}
                  {item.preview ?? 'No messages yet'}
                </Text>
                {item.unread ? (
                  <View style={s.unread}>
                    <Text style={s.unreadText}>{item.unread > 99 ? '99+' : item.unread}</Text>
                  </View>
                ) : null}
              </View>
            </View>
          </Pressable>
        )}
      />
    </SafeAreaView>
  );
}

function SideTab({ label, count, on, onPress }: { label: string; count: number; on: boolean; onPress: () => void }) {
  return (
    <Pressable accessibilityRole="tab" accessibilityState={{ selected: on }} onPress={onPress} style={[s.side, on ? { backgroundColor: colors.iris } : null]}>
      <Text style={[styles.label, { fontWeight: '600', color: on ? colors.onIris : colors.ink2 }]}>{label}</Text>
      {count ? (
        <View style={[s.sideCount, on ? { backgroundColor: colors.onIris } : null]}>
          <Text style={[s.unreadText, { color: on ? colors.iris : colors.ink }]}>{count > 99 ? '99+' : count}</Text>
        </View>
      ) : null}
    </Pressable>
  );
}

const s = StyleSheet.create({
  sides: { flexDirection: 'row', gap: 4, padding: 4, borderRadius: radius.md, backgroundColor: colors.sunken },
  side: { flex: 1, minHeight: 44, flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8, borderRadius: 10 },
  sideCount: { minWidth: 20, height: 20, paddingHorizontal: 6, borderRadius: 10, backgroundColor: colors.surface, alignItems: 'center', justifyContent: 'center' },
  newButton: { width: 44, height: 44, borderRadius: 22, backgroundColor: colors.iris, alignItems: 'center', justifyContent: 'center' },
  search: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 44, paddingHorizontal: 14, borderRadius: radius.md, backgroundColor: colors.surface, ...shadow },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 12, borderRadius: radius.md, backgroundColor: colors.surface, ...shadow },
  avatar: { width: 44, height: 44, borderRadius: radius.md, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
  unread: { minWidth: 20, height: 20, paddingHorizontal: 6, borderRadius: 10, backgroundColor: colors.iris, alignItems: 'center', justifyContent: 'center' },
  unreadText: { color: colors.onIris, fontSize: 11, fontWeight: '700' },
});
