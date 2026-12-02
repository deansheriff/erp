/** Approvals waiting for me (design: app.approvals): leave, expenses, timesheets and
 * corrections in one list. Deciding in the app comes with Phase 14e; until then each
 * opens on the web. */

import * as Linking from 'expo-linking';
import { useState } from 'react';
import { ScrollView, Text, View } from 'react-native';

import { Alert, Badge, Empty, ListRow, Loading, Screen, Segments, styles, type IconName } from '../components/ui';
import { ago } from '../lib/format';
import { useSession } from '../lib/session';
import type { Tone } from '../lib/theme';
import { useApi } from '../lib/useApi';

type Item = { kind: string; id: string; person: string; summary: string; link: string; since: string | null };
type Approvals = { counts: Record<string, number>; items: Item[] };

const KIND: Record<string, { icon: IconName; tone: Tone; label: string }> = {
  leave: { icon: 'beach-access', tone: 'info', label: 'Leave' },
  expense: { icon: 'receipt-long', tone: 'warning', label: 'Expenses' },
  timesheet: { icon: 'timer', tone: 'iris', label: 'Timesheets' },
  correction: { icon: 'edit-calendar', tone: 'success', label: 'Attendance' },
};

export default function Approvals() {
  const { server } = useSession();
  const { data, error, refreshing, reload, loading } = useApi<Approvals>('/approvals');
  const [kind, setKind] = useState('all');
  const items = (data?.items ?? []).filter((i) => kind === 'all' || i.kind === kind);
  const kinds = Object.keys(data?.counts ?? {}).filter((k) => data?.counts[k]);

  return (
    <Screen edges={['bottom']} onRefresh={reload} refreshing={refreshing}>
      {error ? <Alert text={error} /> : null}
      {loading ? <Loading /> : null}
      {data ? (
        <>
          {kinds.length > 1 ? (
            <ScrollView horizontal showsHorizontalScrollIndicator={false}>
              <View style={{ minWidth: '100%' }}>
                <Segments
                  value={kind}
                  onChange={setKind}
                  options={[
                    { value: 'all', label: 'All', count: data.items.length },
                    ...kinds.map((k) => ({ value: k, label: KIND[k]?.label ?? k, count: data.counts[k] })),
                  ]}
                />
              </View>
            </ScrollView>
          ) : null}
          {items.length ? (
            <View style={{ gap: 10 }}>
              {items.map((i) => {
                const k = KIND[i.kind] ?? { icon: 'fact-check' as IconName, tone: 'neutral' as Tone, label: i.kind };
                return (
                  <ListRow
                    key={`${i.kind}-${i.id}`}
                    icon={k.icon}
                    tone={k.tone}
                    title={i.person}
                    subtitle={`${i.summary}${i.since ? ` · ${ago(i.since)}` : ''}`}
                    badge={<Badge tone={k.tone} label={k.label} />}
                    onPress={() => server && void Linking.openURL(`${server}${i.link}`)}
                  />
                );
              })}
            </View>
          ) : (
            <Empty icon="task-alt" title="Nothing to decide" text="Requests waiting for your decision appear here." />
          )}
          {items.length ? (
            <Text style={[styles.muted, { textAlign: 'center' }]}>Each opens on the web for now. Approving in the app is coming next.</Text>
          ) : null}
        </>
      ) : null}
    </Screen>
  );
}
