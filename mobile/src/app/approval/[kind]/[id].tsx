/** One request waiting for my decision (design: app.approval): who and what, the details
 * the module gives, a note, and Approve / Reject (and Return, for expenses). Each module's
 * own rules decide whether a note is needed. */

import { router, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { Alert, Badge, Button, Card, Field, Icon, ListRow, Loading, Screen, styles } from '../../../components/ui';
import { messageOf } from '../../../lib/api';
import { openAttachment } from '../../../lib/files';
import { initials } from '../../../lib/format';
import { useSession } from '../../../lib/session';
import { colors, radius } from '../../../lib/theme';
import { useApi } from '../../../lib/useApi';

type Detail = {
  kind: string;
  kind_label: string;
  id: string;
  person: string;
  title: string;
  facts: { label: string; value: string }[];
  text: string | null;
  lines: { title: string; subtitle: string | null; amount: string | null; file_url: string | null }[];
  flags: string[];
  history: { label: string; note: string }[];
  decisions: string[];
};

const LABELS: Record<string, string> = { approve: 'Approve', reject: 'Reject', return: 'Send back' };

export default function Approval() {
  const { kind, id } = useLocalSearchParams<{ kind: string; id: string }>();
  const { api, server, token } = useSession();
  const { data, error, loading } = useApi<Detail>(`/approvals/${kind}/${id}`);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const decide = async (decision: string) => {
    setBusy(decision);
    setProblem(null);
    try {
      await api('POST', `/approvals/${kind}/${id}`, { json: { decision, note } });
      setDone(decision === 'approve' ? 'Approved.' : decision === 'reject' ? 'Rejected. They can see your note.' : 'Sent back for changes.');
      setTimeout(() => router.back(), 1000);
    } catch (e) {
      setProblem(messageOf(e));
    } finally {
      setBusy(null);
    }
  };

  const open = async (url: string, name: string) => {
    if (!server || !token) return;
    try {
      await openAttachment(server, token, url, name);
    } catch {
      setProblem("That receipt couldn't be opened. Try again when you have signal.");
    }
  };

  return (
    <Screen edges={['bottom']}>
      {error ? <Alert text={error} /> : null}
      {loading ? <Loading /> : null}
      {data ? (
        <>
          <View style={styles.row}>
            <Badge tone={data.decisions.length ? 'warning' : 'neutral'} label={data.decisions.length ? 'Waiting for you' : 'Not yours to decide'} />
            <Badge tone="iris" label={data.kind_label} />
          </View>

          <Card>
            <View style={s.person}>
              <View style={s.avatar}>
                <Text style={[styles.h2, { color: colors.iris }]}>{initials(data.person)}</Text>
              </View>
              <View style={{ flex: 1 }}>
                <Text style={styles.h2}>{data.person}</Text>
                <Text style={styles.bodySm}>{data.title}</Text>
              </View>
            </View>
            <View style={{ gap: 8 }}>
              {data.facts.map((f) => (
                <View key={f.label} style={s.fact}>
                  <Text style={styles.muted}>{f.label}</Text>
                  <Text style={[styles.label, { fontWeight: '600', flexShrink: 1, textAlign: 'right' }]}>{f.value}</Text>
                </View>
              ))}
            </View>
            {data.text ? (
              <View style={s.quote}>
                <Icon name="format-quote" size={18} color={colors.iris} />
                <Text style={[styles.bodySm, { flex: 1, fontStyle: 'italic', color: colors.ink }]}>{data.text}</Text>
              </View>
            ) : null}
            {data.flags.map((f) => (
              <View key={f} style={[s.quote, { backgroundColor: colors.warningBg }]}>
                <Icon name="warning-amber" size={18} color={colors.warningText} />
                <Text style={[styles.bodySm, { flex: 1, color: colors.warningText }]}>{f}</Text>
              </View>
            ))}
          </Card>

          {data.lines.length ? (
            <View style={{ gap: 8 }}>
              {data.lines.map((line, i) => (
                <ListRow
                  key={`${line.title}-${i}`}
                  icon={line.file_url ? 'receipt-long' : 'notes'}
                  tone={line.file_url ? 'iris' : 'neutral'}
                  title={line.title}
                  subtitle={line.subtitle}
                  badge={line.amount ? <Text style={[styles.label, { fontWeight: '700' }]}>{line.amount}</Text> : undefined}
                  onPress={line.file_url ? () => void open(line.file_url as string, 'receipt') : undefined}
                />
              ))}
            </View>
          ) : null}

          {data.history.length ? (
            <View style={{ gap: 6 }}>
              <Text style={styles.overline}>SO FAR</Text>
              {data.history.map((h, i) => (
                <Text key={i} style={styles.bodySm}>
                  {h.label}
                  {h.note ? `: ${h.note}` : ''}
                </Text>
              ))}
            </View>
          ) : null}

          {data.decisions.length ? (
            <>
              <Field label="Note" value={note} onChangeText={setNote} multiline maxLength={2000} placeholder="Needed if you reject. They'll see it." hint="Kept with the request and shown to them." />
              {problem ? <Alert text={problem} /> : null}
              {done ? <Alert tone="success" text={done} /> : null}
              <View style={{ gap: 8 }}>
                {data.decisions.includes('approve') ? (
                  <Button icon="check-circle" label={LABELS.approve} onPress={() => void decide('approve')} busy={busy === 'approve'} disabled={!!busy || !!done} />
                ) : null}
                <View style={{ flexDirection: 'row', gap: 8 }}>
                  {data.decisions
                    .filter((d) => d !== 'approve')
                    .map((d) => (
                      <View key={d} style={{ flex: 1 }}>
                        <Button
                          variant={d === 'reject' ? 'danger' : 'secondary'}
                          icon={d === 'reject' ? 'close' : 'undo'}
                          label={LABELS[d] ?? d}
                          onPress={() => void decide(d)}
                          busy={busy === d}
                          disabled={!!busy || !!done}
                        />
                      </View>
                    ))}
                </View>
              </View>
            </>
          ) : (
            <Alert tone="info" text="Someone else decides this one, or it's already been decided." />
          )}
        </>
      ) : null}
    </Screen>
  );
}

const s = StyleSheet.create({
  person: { flexDirection: 'row', alignItems: 'center', gap: 14 },
  avatar: { width: 52, height: 52, borderRadius: radius.md, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
  fact: { flexDirection: 'row', justifyContent: 'space-between', gap: 12, paddingVertical: 8, paddingHorizontal: 12, borderRadius: 8, backgroundColor: colors.sunken },
  quote: { flexDirection: 'row', gap: 8, padding: 12, borderRadius: 8, backgroundColor: colors.sunken },
});
