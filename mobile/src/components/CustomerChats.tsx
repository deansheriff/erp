/** The Customers side of the Chat tab (design: app.customer_chats): open, pending and
 * resolved chats of the person's branches, searched and filtered by the server. */

import { router, useFocusEffect } from 'expo-router';
import { useCallback, useEffect, useRef, useState, type ReactElement } from 'react';
import { ActivityIndicator, FlatList, Pressable, RefreshControl, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';

import { messageOf } from '../lib/api';
import { LIST_POLL_MS, listPath, type ChatList, type CustomerChat, type ListFilters, type Tab } from '../lib/conversations';
import { useSession } from '../lib/session';
import { colors, radius, shadow } from '../lib/theme';
import { CustomerAvatar } from './channels';
import { Sheet } from './Sheet';
import { Alert, Badge, Button, Empty, Icon, Loading, styles } from './ui';

const NO_FILTERS = { branch: '', channel: '', assigned: 'anyone' } as const;
const TABS: { value: Tab; label: string }[] = [
  { value: 'open', label: 'Open' },
  { value: 'pending', label: 'Pending' },
  { value: 'resolved', label: 'Resolved' },
];

export function CustomerChats({ top }: { top: ReactElement }) {
  const { api } = useSession();
  const [filters, setFilters] = useState<ListFilters>({ tab: 'open', q: '', ...NO_FILTERS });
  const [typed, setTyped] = useState('');
  const [list, setList] = useState<ChatList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [growing, setGrowing] = useState(false);
  const [choosing, setChoosing] = useState(false);
  /** Just switched tab: the old tab's chats aren't shown under the new name. */
  const [switching, setSwitching] = useState(false);
  /** Which request is the newest: an older answer is dropped. */
  const latest = useRef(0);
  const pages = useRef(1);

  const load = useCallback(
    async (upTo = pages.current) => {
      const mine = ++latest.current;
      try {
        // Every page on show, so a chat that moved or was resolved is right everywhere.
        const found = await Promise.all(Array.from({ length: upTo }, (_, i) => api<ChatList>('GET', listPath(filters, i + 1))));
        if (mine !== latest.current) return;
        const rows = new Map<string, CustomerChat>();
        for (const page of found) for (const row of page.chats) if (!rows.has(row.id)) rows.set(row.id, row);
        pages.current = upTo;
        setList({ ...found[0], more: found[found.length - 1].more, chats: [...rows.values()] });
        setError(null);
        setSwitching(false);
      } catch (e) {
        if (mine !== latest.current) return;
        setError(messageOf(e));
        setSwitching(false);
      }
    },
    [api, filters],
  );

  useFocusEffect(
    useCallback(() => {
      void load();
      const timer = setInterval(() => void load(), LIST_POLL_MS);
      return () => clearInterval(timer);
    }, [load]),
  );

  const change = useCallback((next: Partial<ListFilters>) => {
    pages.current = 1;
    setFilters((now) => ({ ...now, ...next }));
  }, []);

  useEffect(() => {
    if (typed.trim() === filters.q) return;
    const timer = setTimeout(() => change({ q: typed.trim() }), 350);
    return () => clearTimeout(timer);
  }, [typed, filters.q, change]);

  const more = async () => {
    if (!list?.more || growing) return;
    setGrowing(true);
    await load(pages.current + 1);
    setGrowing(false);
  };

  const filtered = !!filters.branch || !!filters.channel || filters.assigned !== 'anyone';

  return (
    <>
      <FlatList
        data={switching ? [] : (list?.chats ?? [])}
        keyExtractor={(c) => c.id}
        contentContainerStyle={[styles.content, { gap: 8 }]}
        keyboardShouldPersistTaps="handled"
        onEndReached={() => void more()}
        onEndReachedThreshold={0.4}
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
            <View style={{ flexDirection: 'row', gap: 8 }}>
              <View style={s.search}>
                <Icon name="search" size={20} color={colors.ink3} />
                <TextInput
                  value={typed}
                  onChangeText={setTyped}
                  placeholder="Search name or number"
                  placeholderTextColor={colors.ink3}
                  style={[styles.body, { flex: 1 }]}
                  accessibilityLabel="Search customer chats"
                  autoCorrect={false}
                  returnKeyType="search"
                />
              </View>
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={filtered ? 'Filter chats, filters on' : 'Filter chats'}
                onPress={() => setChoosing(true)}
                style={s.filter}
              >
                <Icon name="tune" size={22} color={colors.ink} />
                {filtered ? <View style={s.filterOn} /> : null}
              </Pressable>
            </View>
            <View style={{ flexDirection: 'row', gap: 8 }} accessibilityRole="tablist">
              {TABS.map((t) => {
                const on = filters.tab === t.value;
                const count = t.value === 'resolved' ? 0 : (list?.counts[t.value] ?? 0);
                return (
                  <Pressable
                    key={t.value}
                    accessibilityRole="tab"
                    accessibilityState={{ selected: on }}
                    onPress={() => {
                      if (on) return;
                      setSwitching(true);
                      change({ tab: t.value });
                    }}
                    style={[s.pill, on ? { backgroundColor: colors.iris, borderColor: colors.iris } : null]}
                  >
                    <Text style={[styles.label, { color: on ? colors.onIris : colors.ink2 }]}>
                      {t.label}
                      {count ? <Text style={{ opacity: 0.75 }}>{`  ${count}`}</Text> : null}
                    </Text>
                  </Pressable>
                );
              })}
            </View>
            {error ? <Alert text={error} /> : null}
            {(!list && !error) || switching ? <Loading /> : null}
          </View>
        }
        ListEmptyComponent={
          !list || switching ? undefined : !list.set_up ? (
            <Empty icon="forum" title="Nothing to show yet" text="Customer conversations appear here once an administrator chooses which Chatwoot inboxes to show, in Conversations settings on the web." />
          ) : (
            <Empty icon="forum" title={`No ${filters.tab} chats${filtered || filters.q ? ' match' : ''}`} />
          )
        }
        ListFooterComponent={growing ? <ActivityIndicator color={colors.iris} style={{ padding: 12 }} /> : undefined}
        renderItem={({ item }) => <Row chat={item} />}
      />

      <Sheet open={choosing} title="Filter chats" onClose={() => setChoosing(false)}>
        <ScrollView style={{ flexShrink: 1 }} contentContainerStyle={{ gap: 16, paddingBottom: 16 }}>
          {(list?.branches.length ?? 0) > 1 ? (
            <Choices
              label="Branch"
              value={filters.branch}
              options={[{ value: '', label: 'All branches' }, ...(list?.branches ?? []).map((b) => ({ value: b.id, label: b.name }))]}
              onChange={(branch) => change({ branch })}
            />
          ) : null}
          <Choices
            label="Channel"
            value={filters.channel}
            options={[{ value: '', label: 'All channels' }, ...(list?.channels ?? []).map((c) => ({ value: c.key, label: c.label }))]}
            onChange={(channel) => change({ channel })}
          />
          <Choices
            label="Who has the chat"
            value={filters.assigned}
            options={[
              { value: 'anyone', label: 'Anyone' },
              { value: 'me', label: 'Me' },
              { value: 'unassigned', label: 'Unassigned' },
            ]}
            onChange={(assigned) => change({ assigned: assigned as ListFilters['assigned'] })}
          />
        </ScrollView>
        <View style={{ flexDirection: 'row', gap: 8 }}>
          {filtered ? (
            <View style={{ flex: 1 }}>
              <Button variant="secondary" label="Clear" onPress={() => change(NO_FILTERS)} />
            </View>
          ) : null}
          <View style={{ flex: 1 }}>
            <Button label="Show chats" onPress={() => setChoosing(false)} />
          </View>
        </View>
      </Sheet>
    </>
  );
}

function Choices({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: { value: string; label: string }[];
  onChange: (value: string) => void;
}) {
  return (
    <View style={{ gap: 8 }} accessibilityRole="radiogroup" accessibilityLabel={label}>
      <Text style={styles.fieldLabel}>{label}</Text>
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
        {options.map((o) => {
          const on = o.value === value;
          return (
            <Pressable
              key={o.value}
              accessibilityRole="radio"
              accessibilityState={{ checked: on }}
              onPress={() => onChange(o.value)}
              style={[s.pill, on ? { backgroundColor: colors.iris, borderColor: colors.iris } : null]}
            >
              <Text style={[styles.label, { color: on ? colors.onIris : colors.ink2 }]}>{o.label}</Text>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

function Row({ chat: c }: { chat: CustomerChat }) {
  return (
    <Pressable accessibilityRole="button" onPress={() => router.push(`/customers/${c.id}`)} style={({ pressed }) => [s.row, pressed ? { opacity: 0.9 } : null]}>
      <CustomerAvatar initials={c.initials} channel={c.channel} label={c.channel_label} />
      <View style={{ flex: 1, minWidth: 0, gap: 2 }}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
          {c.unread ? <View style={styles.unreadDot} accessibilityLabel="Unread" /> : null}
          <Text style={[styles.h3, { flex: 1, fontWeight: c.unread ? '700' : '600' }]} numberOfLines={1}>
            {c.name}
          </Text>
          <Text style={[styles.muted, { fontSize: 12 }]}>{c.when}</Text>
        </View>
        <Text style={[styles.muted, c.unread ? { color: colors.ink, fontWeight: '600' } : { color: colors.ink2 }]} numberOfLines={1}>
          {c.preview}
        </Text>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 4 }}>
          <Text style={[styles.muted, { flex: 1, fontSize: 12 }]} numberOfLines={1}>
            {[c.branch, c.status === 'snoozed' ? 'Snoozed' : null].filter(Boolean).join(' · ')}
          </Text>
          {c.assignee ? (
            <Text style={[styles.label, { fontSize: 12, color: colors.ink2, maxWidth: '50%' }]} numberOfLines={1}>
              {c.mine ? 'You' : c.assignee}
            </Text>
          ) : (
            <Badge tone="warning" label="Unassigned" />
          )}
        </View>
      </View>
    </Pressable>
  );
}

const s = StyleSheet.create({
  search: { flex: 1, flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 44, paddingHorizontal: 14, borderRadius: radius.md, backgroundColor: colors.surface, ...shadow },
  filter: { width: 44, height: 44, borderRadius: radius.md, backgroundColor: colors.surface, alignItems: 'center', justifyContent: 'center', ...shadow },
  filterOn: { position: 'absolute', top: 9, right: 9, width: 9, height: 9, borderRadius: 5, backgroundColor: colors.iris, borderWidth: 1.5, borderColor: colors.surface },
  pill: { minHeight: 40, paddingHorizontal: 14, borderRadius: radius.pill, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface, alignItems: 'center', justifyContent: 'center' },
  row: { flexDirection: 'row', alignItems: 'flex-start', gap: 12, padding: 12, borderRadius: radius.md, backgroundColor: colors.surface, ...shadow },
});
