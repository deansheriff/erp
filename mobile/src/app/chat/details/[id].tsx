/** Chat details (design: app.chat_details): members, pinned messages and files; group
 * admins rename the group and add or remove people; anyone can leave a group. */

import { router, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { Alert as SystemAlert, Text, View } from 'react-native';

import { Alert, Badge, Button, Card, Field, ListRow, Loading, Screen, SectionTitle, styles } from '../../../components/ui';
import { messageOf } from '../../../lib/api';
import { openAttachment } from '../../../lib/files';
import { ago } from '../../../lib/format';
import { useSession } from '../../../lib/session';
import { useApi } from '../../../lib/useApi';

type Details = {
  id: string;
  kind: 'direct' | 'group' | 'channel';
  title: string;
  read_only: boolean;
  is_admin: boolean;
  members: { user_id: string; name: string; role: string }[];
  moderators: string[];
  pins: { message_id: string; sender: string; body: string; pinned_at: string }[];
  files: { url: string; name: string; size_bytes: number; sender: string; sent_at: string }[];
};

export default function ChatDetails() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api, me, server, token } = useSession();
  const { data, error, loading, reload } = useApi<Details>(`/chat/${id}`);
  const [title, setTitle] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const change = async (action: string, body: Record<string, unknown>, done: string) => {
    setProblem(null);
    try {
      await api('POST', `/chat/${id}/${action}`, { json: body });
      if (action === 'leave') {
        router.dismissTo('/chat');
        return;
      }
      setNotice(done);
      await reload();
    } catch (e) {
      setProblem(messageOf(e));
    }
  };

  const leave = () =>
    SystemAlert.alert('Leave this group?', "You won't see new messages unless someone adds you again.", [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Leave', style: 'destructive', onPress: () => void change('leave', {}, '') },
    ]);

  const remove = (userId: string, name: string) =>
    SystemAlert.alert(`Remove ${name}?`, 'They stop seeing this group.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Remove', style: 'destructive', onPress: () => void change('remove', { user_id: userId }, `${name} was removed.`) },
    ]);

  return (
    <Screen edges={['bottom']}>
      {error ? <Alert text={error} /> : null}
      {problem ? <Alert text={problem} /> : null}
      {notice ? <Alert tone="success" text={notice} /> : null}
      {loading ? <Loading /> : null}
      {data ? (
        <>
          <Card>
            <Text style={styles.overline}>{data.kind === 'channel' ? 'DEPARTMENT CHANNEL' : data.kind === 'group' ? 'GROUP' : 'DIRECT MESSAGE'}</Text>
            <Text style={styles.h1}>{data.title}</Text>
            {data.read_only ? <Badge tone="neutral" label="Read-only" /> : null}
            {data.is_admin ? (
              <View style={{ gap: 8 }}>
                <Field label="Group name" value={title ?? data.title} onChangeText={setTitle} maxLength={120} />
                <Button variant="secondary" label="Rename" disabled={!title || title === data.title} onPress={() => void change('rename', { title }, 'Renamed.')} />
              </View>
            ) : null}
          </Card>

          {data.pins.length ? (
            <View style={{ gap: 8 }}>
              <SectionTitle title="Pinned" count={data.pins.length} />
              {data.pins.map((p) => (
                <ListRow key={p.message_id} icon="push-pin" tone="iris" title={p.body || 'An attachment'} subtitle={`${p.sender} · pinned ${ago(p.pinned_at)}`} />
              ))}
            </View>
          ) : null}

          <View style={{ gap: 8 }}>
            <SectionTitle title="Members" count={data.members.length} />
            {data.kind === 'channel' && data.moderators.length ? <Text style={styles.muted}>Moderated by {data.moderators.join(', ')}</Text> : null}
            {data.members.map((m) => (
              <ListRow
                key={m.user_id}
                icon="person"
                tone={m.role === 'admin' ? 'iris' : 'neutral'}
                title={m.user_id === me?.id ? `${m.name} (you)` : m.name}
                badge={m.role === 'admin' ? <Badge tone="iris" label="Admin" /> : undefined}
                onPress={data.is_admin && m.user_id !== me?.id ? () => remove(m.user_id, m.name) : undefined}
              />
            ))}
            {data.is_admin ? <Text style={styles.muted}>Tap someone to remove them.</Text> : null}
          </View>

          {data.files.length ? (
            <View style={{ gap: 8 }}>
              <SectionTitle title="Files" count={data.files.length} />
              {data.files.map((f) => (
                <ListRow
                  key={f.url}
                  icon="description"
                  tone="neutral"
                  title={f.name}
                  subtitle={`${f.sender} · ${ago(f.sent_at)}`}
                  onPress={() => server && token && void openAttachment(server, token, f.url, f.name).catch(() => setProblem("That file couldn't be opened."))}
                />
              ))}
            </View>
          ) : null}

          {data.kind === 'group' ? <Button variant="danger" icon="logout" label="Leave group" onPress={leave} /> : null}
        </>
      ) : null}
    </Screen>
  );
}
