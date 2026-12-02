/** Today (design: app.today): the greeting, the clock card, what's waiting, and shortcuts. */

import { router } from 'expo-router';
import { useCallback, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { useFocusEffect } from 'expo-router';

import { ClockCard } from '../../components/ClockCard';
import { Badge, Icon, ListRow, Screen, SectionTitle, styles, type IconName } from '../../components/ui';
import { useClock } from '../../lib/clock';
import { firstName, greeting, longToday, orgInitials, shortDay } from '../../lib/format';
import { dateSpan, dayCount, type MyLeave } from '../../lib/leave';
import type { Conversation } from '../../lib/chat';
import { useSession } from '../../lib/session';
import { colors, radius, shadow, type Tone } from '../../lib/theme';

type Summary = { unread: number; unread_by_kind: Record<string, number>; approvals_waiting: number };
type Feed = { to_acknowledge: number; can_post: boolean; announcements: { id: string; title: string; poster: string; requires_ack: boolean; acknowledged: boolean }[] };

export default function TodayScreen() {
  const { api, me, organisation } = useSession();
  const { refresh } = useClock();
  const [summary, setSummary] = useState<Summary | null>(null);
  const [feed, setFeed] = useState<Feed | null>(null);
  const [leave, setLeave] = useState<MyLeave | null>(null);
  const [chats, setChats] = useState<Conversation[]>([]);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    const results = await Promise.allSettled([
      api<Summary>('GET', '/notifications/summary'),
      api<Feed>('GET', '/announcements?tab=to_acknowledge'),
      refresh(),
      api<MyLeave>('GET', '/leave'),
      api<{ conversations: Conversation[] }>('GET', '/chat'),
    ]);
    const [s, f, , l, c] = results;
    if (c.status === 'fulfilled') setChats((c.value as { conversations: Conversation[] }).conversations.filter((x) => x.unread > 0));
    if (s.status === 'fulfilled') setSummary(s.value as Summary);
    if (f.status === 'fulfilled') setFeed(f.value as Feed);
    if (l.status === 'fulfilled') setLeave(l.value as MyLeave);
  }, [api, refresh]);

  useFocusEffect(
    useCallback(() => {
      void load();
    }, [load]),
  );

  const pull = async () => {
    setRefreshing(true);
    await load();
    setRefreshing(false);
  };

  const annual = leave?.balances.find((b) => b.has_balance);
  const unacknowledged = feed?.announcements.filter((a) => a.requires_ack && !a.acknowledged) ?? [];
  const waiting: { key: string; icon: IconName; tone: Tone; title: string; subtitle: string; badge: [Tone, string]; go: () => void }[] = [];
  if (summary?.approvals_waiting) {
    waiting.push({
      key: 'approvals',
      icon: 'fact-check',
      tone: 'iris',
      title: `${summary.approvals_waiting} waiting for your decision`,
      subtitle: 'Leave, expenses, timesheets and corrections',
      badge: ['danger', 'Action required'],
      go: () => router.push('/approvals'),
    });
  }
  for (const a of unacknowledged.slice(0, 3)) {
    waiting.push({
      key: a.id,
      icon: 'campaign',
      tone: 'warning',
      title: a.title,
      subtitle: `From ${a.poster} · please acknowledge`,
      badge: ['warning', 'Acknowledge'],
      go: () => router.push(`/announcements/${a.id}`),
    });
  }
  const soon = new Date();
  soon.setDate(soon.getDate() + 7);
  const soonIso = `${soon.getFullYear()}-${String(soon.getMonth() + 1).padStart(2, '0')}-${String(soon.getDate()).padStart(2, '0')}`;
  for (const r of leave?.upcoming.filter((x) => x.status === 'approved' && x.start <= soonIso) ?? []) {
    waiting.push({
      key: r.id,
      icon: 'beach-access',
      tone: 'info',
      title: `Your ${r.type.toLowerCase()} starts ${shortDay(r.start)}`,
      subtitle: `${dayCount(r.days)} · ${dateSpan(r.start, r.end)}`,
      badge: ['info', 'Upcoming'],
      go: () => router.push('/leave'),
    });
  }
  for (const c of chats.slice(0, 3)) {
    waiting.push({
      key: `chat-${c.id}`,
      icon: 'forum',
      tone: 'iris',
      title: c.title,
      subtitle: c.preview ?? 'New messages',
      badge: ['iris', `${c.unread} unread`],
      go: () => router.push(`/chat/${c.id}`),
    });
  }
  if (summary?.unread) {
    waiting.push({
      key: 'inbox',
      icon: 'notifications',
      tone: 'info',
      title: `${summary.unread} unread notification${summary.unread === 1 ? '' : 's'}`,
      subtitle: 'In your inbox',
      badge: ['iris', `${summary.unread} new`],
      go: () => router.push('/inbox'),
    });
  }

  return (
    <Screen onRefresh={pull} refreshing={refreshing}>
      <View style={styles.pageHeader}>
        <View style={s.mark}>
          <Text style={s.markText}>{orgInitials(organisation)}</Text>
        </View>
        <View style={{ flex: 1 }}>
          <Text style={styles.overline} numberOfLines={1}>
            {(organisation ?? 'Kxmeleon').toUpperCase()}
          </Text>
          <Text style={styles.h3}>Today</Text>
        </View>
        <Pressable accessibilityRole="button" accessibilityLabel="Inbox" onPress={() => router.push('/inbox')} style={s.bell}>
          <Icon name="notifications-none" size={24} color={colors.ink2} />
          {summary?.unread ? <View style={s.bellDot} /> : null}
        </Pressable>
      </View>

      <View>
        <Text style={styles.h1}>
          {greeting()}
          {me ? `, ${firstName(me.full_name)}` : ''}
        </Text>
        <Text style={styles.muted}>{longToday()}</Text>
      </View>

      <ClockCard />

      <View style={{ gap: 12 }}>
        <SectionTitle title="Waiting for you" count={waiting.length || undefined} />
        {waiting.length ? (
          waiting.map((w) => (
            <ListRow
              key={w.key}
              icon={w.icon}
              tone={w.tone}
              title={w.title}
              subtitle={w.subtitle}
              badge={<Badge tone={w.badge[0]} label={w.badge[1]} />}
              onPress={w.go}
            />
          ))
        ) : (
          <View style={s.clear}>
            <Icon name="done-all" size={20} color={colors.successText} />
            <Text style={[styles.bodySm, { flex: 1 }]}>Nothing waiting for you. You're all caught up.</Text>
          </View>
        )}
      </View>

      <View style={{ gap: 12 }}>
        <SectionTitle title="Quick actions" />
        <View style={s.grid}>
          <Quick icon="beach-access" tone="iris" title="Request leave" hint={annual ? `${annual.available} days left` : 'Time off'} onPress={() => router.push('/leave/new')} />
          <Quick icon="receipt-long" tone="warning" title="Claim expense" hint="From a receipt photo" onPress={() => router.push('/expenses/new')} />
          <Quick icon="campaign" tone="info" title="Announcements" hint={feed?.to_acknowledge ? `${feed.to_acknowledge} to acknowledge` : 'Company news'} onPress={() => router.push('/announcements')} />
          <Quick icon="edit-calendar" tone="success" title="Request a correction" hint="A day you missed" onPress={() => router.push('/correction')} />
        </View>
      </View>
    </Screen>
  );
}

function Quick({ icon, tone, title, hint, onPress }: { icon: IconName; tone: Tone; title: string; hint: string; onPress: () => void }) {
  const palette = { iris: [colors.irisTint, colors.iris], warning: [colors.warningBg, colors.warningText], info: [colors.infoBg, colors.infoText], success: [colors.successBg, colors.successText] } as Record<string, string[]>;
  const [bg, fg] = palette[tone] ?? palette.iris;
  return (
    <Pressable accessibilityRole="button" onPress={onPress} style={({ pressed }) => [s.quick, pressed ? { transform: [{ scale: 0.98 }] } : null]}>
      <View style={[s.quickIcon, { backgroundColor: bg }]}>
        <Icon name={icon} size={22} color={fg} />
      </View>
      <View>
        <Text style={[styles.label, { fontWeight: '600' }]}>{title}</Text>
        <Text style={[styles.muted, { fontSize: 12 }]}>{hint}</Text>
      </View>
    </Pressable>
  );
}

const s = StyleSheet.create({
  mark: { width: 36, height: 36, borderRadius: radius.md, backgroundColor: colors.ink, alignItems: 'center', justifyContent: 'center' },
  markText: { color: colors.onIris, fontSize: 13, fontWeight: '700' },
  bell: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
  bellDot: { position: 'absolute', top: 10, right: 10, width: 8, height: 8, borderRadius: 4, backgroundColor: colors.lime, borderWidth: 2, borderColor: colors.canvas },
  clear: { flexDirection: 'row', alignItems: 'center', gap: 10, padding: 14, borderRadius: radius.md, backgroundColor: colors.successBg },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 12 },
  quick: {
    flexBasis: '47%',
    flexGrow: 1,
    minHeight: 110,
    padding: 16,
    borderRadius: radius.lg,
    backgroundColor: colors.surface,
    justifyContent: 'space-between',
    ...shadow,
  },
  quickIcon: { width: 40, height: 40, borderRadius: radius.md, alignItems: 'center', justifyContent: 'center' },
});
