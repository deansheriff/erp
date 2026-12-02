/** Who has and hasn't acknowledged, for the poster (design: app.announcement_acks). */

import { useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { Text, View } from 'react-native';

import { Alert, Empty, ListRow, Loading, Screen, Segments, styles } from '../../../components/ui';
import { ago } from '../../../lib/format';
import { useApi } from '../../../lib/useApi';

type Acks = { acknowledged: { name: string; at: string | null }[]; not_yet: { name: string }[] };

export default function Acknowledgements() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { data, error, refreshing, reload, loading } = useApi<Acks>(`/announcements/${id}/acknowledgements`);
  const [tab, setTab] = useState<'done' | 'waiting'>('waiting');
  const done = data?.acknowledged ?? [];
  const waiting = data?.not_yet ?? [];
  const total = done.length + waiting.length;

  return (
    <Screen edges={['bottom']} onRefresh={reload} refreshing={refreshing}>
      {error ? <Alert text={error} /> : null}
      {loading ? <Loading /> : null}
      {data ? (
        <>
          <View style={{ gap: 4 }}>
            <Text style={styles.display}>
              {done.length}
              <Text style={styles.muted}> of {total} acknowledged</Text>
            </Text>
          </View>
          <Segments
            value={tab}
            onChange={setTab}
            options={[
              { value: 'waiting', label: "Haven't", count: waiting.length },
              { value: 'done', label: 'Have', count: done.length },
            ]}
          />
          {tab === 'waiting' ? (
            waiting.length ? (
              <View style={{ gap: 8 }}>
                {waiting.map((p) => (
                  <ListRow key={p.name} icon="schedule" tone="warning" title={p.name} subtitle="Not yet" />
                ))}
              </View>
            ) : (
              <Empty icon="task-alt" title="Everyone has acknowledged" />
            )
          ) : done.length ? (
            <View style={{ gap: 8 }}>
              {done.map((p) => (
                <ListRow key={p.name} icon="check-circle" tone="success" title={p.name} subtitle={p.at ? `Acknowledged ${ago(p.at)}` : 'Acknowledged'} />
              ))}
            </View>
          ) : (
            <Empty icon="hourglass-empty" title="Nobody yet" />
          )}
        </>
      ) : null}
    </Screen>
  );
}
