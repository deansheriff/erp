/** One announcement (design: app.announcement): the full text, attachments, and the
 * Acknowledge button when it asks for one. The poster sees how many have acknowledged. */

import { router, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { Alert, Badge, Button, Card, ListRow, Loading, Screen, styles } from '../../components/ui';
import { messageOf } from '../../lib/api';
import type { AnnouncementDetail } from '../../lib/announcements';
import { openAttachment } from '../../lib/files';
import { ago, initials } from '../../lib/format';
import { useSession } from '../../lib/session';
import { colors, radius } from '../../lib/theme';
import { useApi } from '../../lib/useApi';

function size(bytes: number): string {
  if (bytes >= 1_048_576) return `${(bytes / 1_048_576).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export default function AnnouncementScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api, server, token } = useSession();
  const { data, error, refreshing, reload, loading, setData } = useApi<AnnouncementDetail>(`/announcements/${id}`);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const acknowledge = async () => {
    if (!data) return;
    setBusy(true);
    setProblem(null);
    try {
      await api('POST', `/announcements/${id}/acknowledge`);
      setData({ ...data, acknowledged: true });
    } catch (e) {
      setProblem(messageOf(e));
    } finally {
      setBusy(false);
    }
  };

  const open = async (url: string, name: string) => {
    if (!server || !token) return;
    try {
      await openAttachment(server, token, url, name);
    } catch {
      setProblem("That attachment couldn't be opened. Try again when you have signal.");
    }
  };

  return (
    <Screen edges={['bottom']} onRefresh={reload} refreshing={refreshing}>
      {error ? <Alert text={error} /> : null}
      {loading ? <Loading /> : null}
      {data ? (
        <>
          <View style={s.head}>
            <View style={s.avatar}>
              <Text style={[styles.h3, { color: colors.iris }]}>{initials(data.poster)}</Text>
            </View>
            <View style={{ flex: 1 }}>
              <Text style={styles.h3}>{data.poster}</Text>
              <Text style={styles.muted}>
                {ago(data.posted_at)} · {data.audience}
              </Text>
            </View>
            {data.withdrawn ? <Badge tone="danger" label="Withdrawn" /> : null}
          </View>

          <Text style={styles.h1}>{data.title}</Text>

          {data.requires_ack && !data.mine ? (
            data.acknowledged ? (
              <Alert tone="success" icon="check-circle" text="You've acknowledged this." />
            ) : (
              <Alert tone="warning" icon="priority-high" text="Please read this and acknowledge it." />
            )
          ) : null}

          <Card>
            <Text style={[styles.body, { color: colors.ink }]}>{data.body}</Text>
          </Card>

          {data.files.length ? (
            <View style={{ gap: 8 }}>
              <Text style={styles.h3}>Attachments</Text>
              {data.files.map((f) => (
                <ListRow key={f.url} icon="description" tone="neutral" title={f.name} subtitle={size(f.size_bytes)} onPress={() => void open(f.url, f.name)} />
              ))}
            </View>
          ) : null}

          {data.mine && data.requires_ack ? (
            <ListRow
              icon="how-to-reg"
              tone="iris"
              title={`${data.acknowledged_count} of ${data.recipient_count} acknowledged`}
              subtitle="See who has and hasn't"
              onPress={() => router.push(`/announcements/acks/${id}`)}
            />
          ) : null}

          {problem ? <Alert text={problem} /> : null}
          {data.requires_ack && !data.mine && !data.acknowledged ? (
            <Button icon="task-alt" label="Acknowledge" onPress={acknowledge} busy={busy} />
          ) : null}
        </>
      ) : null}
    </Screen>
  );
}

const s = StyleSheet.create({
  head: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  avatar: { width: 44, height: 44, borderRadius: radius.pill, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
});
