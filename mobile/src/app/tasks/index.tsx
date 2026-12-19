/** Tasks (design: app.tasks): work given to AI agents, by status, with a button to give a
 * new one. Anything an agent would change waits for the person to confirm. */

import { router, Stack } from 'expo-router';
import { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Alert, Badge, Empty, Icon, Loading, Screen, Segments, styles } from '../../components/ui';
import type { TaskList, TaskRow } from '../../lib/agents';
import { ago } from '../../lib/format';
import { colors, radius, shadow } from '../../lib/theme';
import { useApi } from '../../lib/useApi';

type Tab = 'waiting' | 'working' | 'done' | 'all';
const EMPTY: Record<Tab, string> = {
  waiting: 'Nothing is waiting for you.',
  working: 'No agent is working on a task of yours.',
  done: 'No finished tasks yet.',
  all: 'Give an agent a task to start.',
};

export default function Tasks() {
  const [tab, setTab] = useState<Tab>('waiting');
  const { data, error, refreshing, reload, loading } = useApi<TaskList>(`/agents/tasks?tab=${tab}`);
  const canGive = !!data && !data.problem && data.agents.length > 0 && data.tasks_left > 0;

  return (
    <Screen edges={['bottom']} onRefresh={reload} refreshing={refreshing}>
      <Stack.Screen
        options={{
          headerRight: () =>
            canGive ? (
              <Pressable accessibilityRole="button" accessibilityLabel="New task" onPress={() => router.push('/tasks/new')} style={s.add}>
                <Icon name="add" size={20} color={colors.onIris} />
                <Text style={[styles.label, { color: colors.onIris, fontWeight: '600' }]}>Task</Text>
              </Pressable>
            ) : null,
        }}
      />
      {error ? <Alert text={error} /> : null}
      {loading ? <Loading /> : null}
      {data ? (
        <>
          {data.problem ? <Alert tone="warning" text={data.problem} /> : null}
          {!data.problem && !data.agents.length ? <Alert tone="info" text="No agent is set up for you yet. An administrator adds agents on the web." /> : null}
          <Text style={styles.muted}>
            {data.tasks_left} of {data.task_cap} tasks left this month
          </Text>
          <Segments
            value={tab}
            onChange={setTab}
            options={data.tabs.map((t) => ({ value: t.key as Tab, label: t.key === 'waiting' ? 'Waiting' : t.label, count: t.key === 'all' || t.key === 'done' ? undefined : t.count }))}
          />
          {data.tasks.length ? data.tasks.map((t) => <Row key={t.id} task={t} />) : <Empty icon="smart-toy" title={EMPTY[tab]} />}
        </>
      ) : null}
    </Screen>
  );
}

function Row({ task: t }: { task: TaskRow }) {
  return (
    <Pressable accessibilityRole="button" onPress={() => router.push(`/tasks/${t.id}`)} style={({ pressed }) => [s.row, pressed ? { backgroundColor: colors.sunken } : null]}>
      <View style={s.tile}>
        <Icon name="smart-toy" size={20} color={colors.iris} />
      </View>
      <View style={{ flex: 1, minWidth: 0, gap: 4 }}>
        <Text style={[styles.muted, { fontSize: 12 }]} numberOfLines={1}>
          {t.number} · {t.agent}
        </Text>
        <Text style={[styles.label, { fontWeight: '600' }]} numberOfLines={2}>
          {t.request}
        </Text>
        <View style={[styles.row, { flexWrap: 'wrap', gap: 8 }]}>
          <Badge tone={t.badge.tone} label={t.badge.label} icon={t.status === 'working' || t.status === 'queued' ? 'autorenew' : undefined} />
          <Text style={[styles.muted, { fontSize: 12 }]}>{ago(t.updated_at)}</Text>
        </View>
      </View>
      <Icon name="chevron-right" size={18} color={colors.ink3} />
    </Pressable>
  );
}

const s = StyleSheet.create({
  add: { flexDirection: 'row', alignItems: 'center', gap: 4, minHeight: 36, paddingHorizontal: 12, borderRadius: radius.md, backgroundColor: colors.iris },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 14, borderRadius: radius.md, backgroundColor: colors.surface, ...shadow },
  tile: { width: 40, height: 40, borderRadius: radius.md, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
});
