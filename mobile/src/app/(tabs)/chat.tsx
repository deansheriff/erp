/** Chats (design: app.chat_list): channels, groups and direct messages, newest first,
 * with unread counts; updated live from the chat socket. */

import { router, useFocusEffect } from 'expo-router';
import { useCallback, useState } from 'react';
import { FlatList, Pressable, RefreshControl, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { Alert, Empty, Icon, Loading, Segments, styles } from '../../components/ui';
import { messageOf } from '../../lib/api';
import { useChatNotices, type Conversation } from '../../lib/chat';
import { ago, orgInitials } from '../../lib/format';
import { useSession } from '../../lib/session';
import { colors, radius, shadow } from '../../lib/theme';

type Filter = 'all' | 'unread' | 'direct' | 'groups';

export default function Chats() {
  const { api, organisation } = useSession();
  const [rows, setRows] = useState<Conversation[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [filter, setFilter] = useState<Filter>('all');
  const [q, setQ] = useState('');

  const load = useCallback(async () => {
    try {
      setRows((await api<{ conversations: Conversation[] }>('GET', '/chat')).conversations);
      setError(null);
    } catch (e) {
      setError(messageOf(e));
    }
  }, [api]);

  useFocusEffect(
    useCallback(() => {
      void load();
    }, [load]),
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
            <View style={styles.pageHeader}>
              <View style={{ flex: 1 }}>
                <Text style={styles.overline}>{(organisation ?? 'Kxmeleon').toUpperCase()}</Text>
                <Text style={styles.h1}>Chats</Text>
              </View>
              <Pressable accessibilityRole="button" accessibilityLabel="New chat" onPress={() => router.push('/chat/new')} style={s.newButton}>
                <Icon name="edit" size={20} color={colors.onIris} />
              </Pressable>
            </View>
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

const s = StyleSheet.create({
  newButton: { width: 44, height: 44, borderRadius: 22, backgroundColor: colors.iris, alignItems: 'center', justifyContent: 'center' },
  search: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 44, paddingHorizontal: 14, borderRadius: radius.md, backgroundColor: colors.surface, ...shadow },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 12, borderRadius: radius.md, backgroundColor: colors.surface, ...shadow },
  avatar: { width: 44, height: 44, borderRadius: radius.md, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
  unread: { minWidth: 20, height: 20, paddingHorizontal: 6, borderRadius: 10, backgroundColor: colors.iris, alignItems: 'center', justifyContent: 'center' },
  unreadText: { color: colors.onIris, fontSize: 11, fontWeight: '700' },
});
