/** Announcements (design: app.announcements): the feed, with what I must acknowledge and,
 * for posters, what I posted. */

import { router, Stack } from 'expo-router';
import { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Alert, Badge, Empty, Icon, Loading, Screen, Segments, styles } from '../../components/ui';
import type { Announcement, Feed } from '../../lib/announcements';
import { ago, initials } from '../../lib/format';
import { colors, radius, shadow } from '../../lib/theme';
import { useApi } from '../../lib/useApi';

type Tab = 'all' | 'to_acknowledge' | 'mine';

export default function Announcements() {
  const [tab, setTab] = useState<Tab>('all');
  const { data, error, refreshing, reload, loading } = useApi<Feed>(`/announcements?tab=${tab}`);

  return (
    <Screen edges={['bottom']} onRefresh={reload} refreshing={refreshing}>
      <Stack.Screen
        options={{
          headerRight: data?.can_post
            ? () => (
                <Pressable accessibilityRole="button" onPress={() => router.push('/announcements/new')} style={s.post}>
                  <Text style={[styles.label, { color: colors.onIris, fontWeight: '600' }]}>Post</Text>
                </Pressable>
              )
            : undefined,
        }}
      />
      <Segments
        value={tab}
        onChange={setTab}
        options={[
          { value: 'all', label: 'All' },
          { value: 'to_acknowledge', label: 'To acknowledge', count: data?.to_acknowledge || undefined },
          ...(data?.can_post ? [{ value: 'mine' as Tab, label: 'Mine' }] : []),
        ]}
      />
      {error ? <Alert text={error} /> : null}
      {loading ? <Loading /> : null}
      {data ? (
        data.announcements.length ? (
          <View style={{ gap: 16 }}>
            {data.announcements.map((a) => (
              <AnnouncementCard key={a.id} item={a} />
            ))}
          </View>
        ) : (
          <Empty
            icon={tab === 'to_acknowledge' ? 'task-alt' : 'campaign'}
            title={tab === 'to_acknowledge' ? "You're all caught up" : 'No announcements yet'}
            text={tab === 'mine' ? 'Announcements you post appear here.' : 'Company announcements will appear here.'}
          />
        )
      ) : null}
    </Screen>
  );
}

function AnnouncementCard({ item }: { item: Announcement }) {
  const needsAck = item.requires_ack && !item.acknowledged && !item.mine;
  return (
    <Pressable
      accessibilityRole="button"
      onPress={() => router.push(`/announcements/${item.id}`)}
      style={({ pressed }) => [s.card, needsAck ? s.cardAck : null, pressed ? { opacity: 0.92 } : null]}
    >
      {needsAck ? <View style={s.ribbon} /> : null}
      <View style={s.head}>
        <View style={s.avatar}>
          <Text style={[styles.h3, { color: colors.iris }]}>{initials(item.poster)}</Text>
        </View>
        <View style={{ flex: 1, minWidth: 0 }}>
          <Text style={styles.h3} numberOfLines={1}>
            {item.poster}
          </Text>
          <Text style={styles.muted} numberOfLines={1}>
            {ago(item.posted_at)}
          </Text>
        </View>
        <View style={s.audience}>
          <Text style={[styles.overline, { color: item.audience === 'Everyone' ? colors.ink3 : colors.iris }]} numberOfLines={1}>
            {item.audience}
          </Text>
        </View>
      </View>

      {needsAck ? (
        <View style={[s.banner, { backgroundColor: colors.warningBg }]}>
          <Icon name="priority-high" size={18} color={colors.warningText} />
          <Text style={[styles.label, { color: colors.warningText, fontWeight: '600' }]}>Please acknowledge</Text>
        </View>
      ) : item.requires_ack && item.acknowledged && !item.mine ? (
        <View style={[s.banner, { backgroundColor: colors.successBg }]}>
          <Icon name="check-circle" size={18} color={colors.successText} />
          <Text style={[styles.label, { color: colors.successText, fontWeight: '600' }]}>Acknowledged by you</Text>
        </View>
      ) : null}

      <View style={{ gap: 4 }}>
        <Text style={[styles.h2, !item.read && !item.mine ? { fontWeight: '700' } : null]}>{item.title}</Text>
        <Text style={styles.bodySm} numberOfLines={2}>
          {item.excerpt}
        </Text>
      </View>

      <View style={s.foot}>
        <View style={styles.row}>
          {item.attachments ? <Badge icon="attach-file" label={`${item.attachments} attachment${item.attachments === 1 ? '' : 's'}`} /> : null}
          {item.withdrawn ? <Badge tone="danger" label="Withdrawn" /> : null}
        </View>
        {item.mine && item.requires_ack ? (
          <Text style={styles.muted}>
            {item.acknowledged_count} of {item.recipient_count} acknowledged
          </Text>
        ) : needsAck ? (
          <View style={s.cta}>
            <Text style={[styles.label, { color: colors.onIris, fontWeight: '600' }]}>Read & acknowledge</Text>
            <Icon name="arrow-forward" size={18} color={colors.onIris} />
          </View>
        ) : (
          <Icon name="chevron-right" size={20} color={colors.ink3} />
        )}
      </View>
    </Pressable>
  );
}

const s = StyleSheet.create({
  post: { minHeight: 36, paddingHorizontal: 14, borderRadius: radius.md, backgroundColor: colors.iris, justifyContent: 'center' },
  card: { backgroundColor: colors.surface, borderRadius: radius.md, padding: 16, gap: 14, overflow: 'hidden', ...shadow },
  cardAck: { shadowOpacity: 0.08, shadowRadius: 12 },
  ribbon: { position: 'absolute', top: 0, left: 0, right: 0, height: 4, backgroundColor: colors.warningText },
  head: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  avatar: { width: 44, height: 44, borderRadius: 22, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
  audience: { maxWidth: 140, paddingHorizontal: 10, paddingVertical: 4, borderRadius: radius.pill, backgroundColor: colors.sunken },
  banner: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: 10, paddingVertical: 8, borderRadius: 8 },
  foot: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  cta: { flexDirection: 'row', alignItems: 'center', gap: 6, minHeight: 40, paddingHorizontal: 14, borderRadius: 8, backgroundColor: colors.iris },
});
