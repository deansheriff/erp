/** Leave (design: app.leave): this year's balances, then my requests with their status,
 * cancel, and the sick note when one is needed. */

import * as ImagePicker from 'expo-image-picker';
import { router, Stack } from 'expo-router';
import { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { Alert, Badge, Button, Empty, Icon, Loading, Screen, SectionTitle, styles } from '../../components/ui';
import { messageOf } from '../../lib/api';
import { dateSpan, dayCount, STATUS, type Balance, type LeaveRequest, type MyLeave } from '../../lib/leave';
import { useSession } from '../../lib/session';
import { colors, radius, shadow } from '../../lib/theme';
import { useApi } from '../../lib/useApi';

type Filter = 'all' | 'pending' | 'approved' | 'history';

export default function Leave() {
  const { api } = useSession();
  const { data, error, refreshing, reload, loading } = useApi<MyLeave>('/leave');
  const [filter, setFilter] = useState<Filter>('all');
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const all = [...(data?.upcoming ?? []), ...(data?.history ?? [])];
  const shown = all.filter((r) =>
    filter === 'all'
      ? true
      : filter === 'pending'
        ? r.status === 'pending'
        : filter === 'approved'
          ? r.status === 'approved'
          : !data?.upcoming.some((u) => u.id === r.id),
  );

  const cancel = async (r: LeaveRequest) => {
    setProblem(null);
    try {
      await api('POST', `/leave/${r.id}/cancel`);
      setNotice('Request cancelled.');
      await reload();
    } catch (e) {
      setProblem(messageOf(e));
    }
  };

  const sickNote = async (r: LeaveRequest) => {
    const permission = await ImagePicker.requestCameraPermissionsAsync();
    if (!permission.granted) {
      setProblem('Allow the camera to photograph the sick note.');
      return;
    }
    const shot = await ImagePicker.launchCameraAsync({ mediaTypes: ['images'], quality: 0.7 });
    if (shot.canceled) return;
    const asset = shot.assets[0];
    const form = new FormData();
    form.append('file', { uri: asset.uri, name: asset.fileName ?? 'sick-note.jpg', type: asset.mimeType ?? 'image/jpeg' } as unknown as Blob);
    try {
      await api('POST', `/leave/${r.id}/certificate`, { form });
      setNotice("Sick note uploaded. It's checked for viruses before anyone opens it.");
      await reload();
    } catch (e) {
      setProblem(messageOf(e));
    }
  };

  return (
    <Screen edges={['bottom']} onRefresh={reload} refreshing={refreshing}>
      <Stack.Screen
        options={{
          headerRight: () => (
            <Pressable accessibilityRole="button" onPress={() => router.push('/leave/new')} style={s.headerButton}>
              <Icon name="add" size={18} color={colors.onIris} />
              <Text style={[styles.label, { color: colors.onIris, fontWeight: '600' }]}>Request</Text>
            </Pressable>
          ),
        }}
      />
      {error ? <Alert text={error} /> : null}
      {problem ? <Alert text={problem} /> : null}
      {notice ? <Alert tone="success" text={notice} /> : null}
      {loading ? <Loading /> : null}
      {data ? (
        <>
          <View style={{ gap: 10 }}>
            <SectionTitle title="Leave balance" action={<Text style={styles.muted}>{data.year}</Text>} />
            <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 10, paddingRight: 16 }}>
              {data.balances.filter((b) => b.has_balance).map((b, i) => (
                <BalanceCard key={b.type_id} balance={b} highlight={i === 0} />
              ))}
            </ScrollView>
          </View>

          <Button icon="add" label="Request leave" onPress={() => router.push('/leave/new')} />

          <View style={{ gap: 10 }}>
            <SectionTitle title="My requests" action={<Text style={styles.muted}>{all.length} in all</Text>} />
            <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 8 }}>
              {(['all', 'pending', 'approved', 'history'] as Filter[]).map((f) => {
                const on = f === filter;
                return (
                  <Pressable
                    key={f}
                    accessibilityRole="tab"
                    accessibilityState={{ selected: on }}
                    onPress={() => setFilter(f)}
                    style={[s.pill, on ? { backgroundColor: colors.ink } : null]}
                  >
                    <Text style={[styles.label, { color: on ? colors.surface : colors.ink2 }]}>{f[0].toUpperCase() + f.slice(1)}</Text>
                  </Pressable>
                );
              })}
            </ScrollView>
            {shown.length ? (
              shown.map((r) => <RequestCard key={r.id} request={r} onCancel={() => void cancel(r)} onSickNote={() => void sickNote(r)} />)
            ) : (
              <Empty icon="beach-access" title="No requests here" text="Leave you request appears here with its status." />
            )}
          </View>
        </>
      ) : null}
    </Screen>
  );
}

function BalanceCard({ balance, highlight }: { balance: Balance; highlight: boolean }) {
  const total = Number(balance.entitlement) + Number(balance.carried_over) + Number(balance.adjustments);
  const left = Number(balance.available);
  const share = total > 0 ? Math.max(0, Math.min(1, left / total)) : 0;
  return (
    <View style={[s.balance, highlight ? { width: 250 } : null]}>
      <Text style={[styles.overline, highlight ? { color: colors.iris } : null]} numberOfLines={1}>
        {balance.type.toUpperCase()}
      </Text>
      <Text style={s.stat}>
        {balance.available}
        <Text style={styles.muted}> days left</Text>
      </Text>
      <Text style={styles.bodySm}>of {total} days this year</Text>
      <View style={s.track}>
        <View style={[s.fill, { width: `${share * 100}%`, backgroundColor: highlight ? colors.iris : colors.limeInk }]} />
      </View>
      <Text style={[styles.muted, { fontSize: 12 }]}>
        Taken {balance.taken}
        {Number(balance.pending) ? ` · ${balance.pending} waiting` : ''}
      </Text>
    </View>
  );
}

function RequestCard({ request: r, onCancel, onSickNote }: { request: LeaveRequest; onCancel: () => void; onSickNote: () => void }) {
  const [tone, label] = STATUS[r.status];
  const rejected = r.decisions.find((d) => d.decision === 'rejected');
  return (
    <View style={s.card}>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between', gap: 8 }}>
        <View style={{ flex: 1 }}>
          <Text style={styles.h3}>
            {r.type}
            <Text style={styles.muted}> · {dayCount(r.days)}</Text>
          </Text>
          <Text style={styles.bodySm}>{dateSpan(r.start, r.end)}</Text>
        </View>
        <Badge tone={tone} label={label} />
      </View>
      {r.status === 'pending' ? (
        <Text style={styles.muted}>{r.step === 'manager' && r.manager ? `With ${r.manager}` : 'With HR'}</Text>
      ) : null}
      {rejected?.note ? (
        <View style={s.note}>
          <Icon name="error-outline" size={16} color={colors.dangerText} />
          <Text style={[styles.bodySm, { flex: 1 }]}>{rejected.note}</Text>
        </View>
      ) : null}
      {r.waiting_for_certificate ? (
        <View style={[s.note, { backgroundColor: colors.warningBg }]}>
          <Icon name="medical-services" size={16} color={colors.warningText} />
          <Text style={[styles.bodySm, { flex: 1, color: colors.warningText }]}>A sick note is needed.</Text>
          <Pressable accessibilityRole="button" onPress={onSickNote}>
            <Text style={[styles.label, { color: colors.iris, fontWeight: '600' }]}>Add photo</Text>
          </Pressable>
        </View>
      ) : null}
      {r.can_cancel ? (
        <Pressable accessibilityRole="button" onPress={onCancel} style={{ alignSelf: 'flex-end', paddingVertical: 4 }}>
          <Text style={[styles.label, { color: colors.dangerText }]}>Cancel request</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

const s = StyleSheet.create({
  headerButton: { flexDirection: 'row', alignItems: 'center', gap: 4, minHeight: 36, paddingHorizontal: 12, borderRadius: radius.md, backgroundColor: colors.iris },
  balance: { width: 220, padding: 16, borderRadius: radius.md, backgroundColor: colors.surface, gap: 4, ...shadow },
  stat: { fontSize: 30, lineHeight: 36, fontWeight: '700', color: colors.ink },
  track: { height: 8, borderRadius: 4, backgroundColor: colors.sunken, overflow: 'hidden', marginTop: 8 },
  fill: { height: 8, borderRadius: 4 },
  pill: { height: 36, paddingHorizontal: 16, borderRadius: radius.pill, backgroundColor: colors.surface, justifyContent: 'center' },
  card: { padding: 16, borderRadius: radius.md, backgroundColor: colors.surface, gap: 8, ...shadow },
  note: { flexDirection: 'row', alignItems: 'center', gap: 8, padding: 8, borderRadius: 8, backgroundColor: colors.sunken },
});
