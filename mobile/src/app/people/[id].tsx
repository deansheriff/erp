/** A colleague (design: app.person): name, position, department, branch and work email,
 * with a direct message and an email. */

import * as Linking from 'expo-linking';
import { router, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { Alert, Button, Card, Loading, Screen, styles } from '../../components/ui';
import { messageOf } from '../../lib/api';
import { useSession } from '../../lib/session';
import { colors } from '../../lib/theme';
import { useApi } from '../../lib/useApi';
import type { Colleague } from './index';

export default function Person() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { data, error, loading } = useApi<Colleague>(`/people/${id}`);
  const { api, me } = useSession();
  const [problem, setProblem] = useState<string | null>(null);

  const message = async (userId: string) => {
    try {
      const chat = await api<{ id: string }>('POST', '/chat/direct', { json: { user_id: userId } });
      router.push(`/chat/${chat.id}`);
    } catch (e) {
      setProblem(messageOf(e));
    }
  };

  return (
    <Screen edges={['bottom']}>
      {error ? <Alert text={error} /> : null}
      {loading ? <Loading /> : null}
      {data ? (
        <>
          <Card style={{ alignItems: 'center' }}>
            <View style={s.avatar}>
              <Text style={[styles.display, { color: colors.iris }]}>{data.initials}</Text>
            </View>
            <View style={{ alignItems: 'center', gap: 2 }}>
              <Text style={styles.h1}>{data.name}</Text>
              <Text style={styles.bodySm}>
                {data.position ? `${data.position}${data.acting ? ' (acting)' : ''}` : 'No position'}
              </Text>
            </View>
          </Card>
          <Card style={{ gap: 4 }}>
            <Fact label="Department" value={data.department} />
            <Fact label="Branch" value={data.branch} />
            <Fact label="Work email" value={data.work_email} />
          </Card>
          {problem ? <Alert text={problem} /> : null}
          {data.user_id && data.user_id !== me?.id ? (
            <Button icon="chat-bubble-outline" label={`Message ${data.name.split(' ')[0]}`} onPress={() => void message(data.user_id as string)} />
          ) : null}
          {data.work_email ? (
            <Button icon="mail-outline" variant="secondary" label={`Email ${data.name.split(' ')[0]}`} onPress={() => void Linking.openURL(`mailto:${data.work_email}`)} />
          ) : null}
        </>
      ) : null}
    </Screen>
  );
}

function Fact({ label, value }: { label: string; value: string | null }) {
  return (
    <View style={s.fact}>
      <Text style={styles.muted}>{label}</Text>
      <Text style={[styles.label, { fontWeight: '600', flexShrink: 1, textAlign: 'right' }]}>{value ?? '—'}</Text>
    </View>
  );
}

const s = StyleSheet.create({
  avatar: { width: 88, height: 88, borderRadius: 44, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
  fact: { flexDirection: 'row', justifyContent: 'space-between', gap: 12, paddingVertical: 10, borderBottomWidth: 1, borderBottomColor: colors.line },
});
