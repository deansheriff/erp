/** Ask about a policy (design: app.assistant): a question answered only from the
 * organisation's policy documents, with the quotes it relied on, checked against them.
 * Shown when the assistant is switched on. */

import { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Alert, Badge, Button, Card, Field, Icon, Loading, Screen, SectionTitle, styles } from '../components/ui';
import { ApiError, messageOf } from '../lib/api';
import { ago } from '../lib/format';
import { useSession } from '../lib/session';
import { colors, radius } from '../lib/theme';
import { useApi } from '../lib/useApi';

type Overview = {
  unavailable: string | null;
  used: number;
  cap: number | null;
  policies: number;
  recent: { id: string; question: string; created_at: string }[];
};
type Answer = {
  id: string | null;
  question: string;
  status?: 'ok' | 'unverified' | 'refused';
  answer?: string;
  found: boolean;
  message?: string | null;
  citations?: { label: string; quote: string; link: string | null }[];
  dropped?: number;
};

export default function Assistant() {
  const { api } = useSession();
  const { data, error, loading, reload } = useApi<Overview>('/assistant');
  const [question, setQuestion] = useState('');
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const ask = async () => {
    setBusy(true);
    setErrors({});
    try {
      setAnswer(await api<Answer>('POST', '/assistant', { json: { question } }));
      await reload();
    } catch (e) {
      setErrors(e instanceof ApiError && Object.keys(e.fields).length ? e.fields : { form: messageOf(e) });
    } finally {
      setBusy(false);
    }
  };

  const openPast = async (id: string) => {
    try {
      setAnswer(await api<Answer>('GET', `/assistant/${id}`));
    } catch (e) {
      setErrors({ form: messageOf(e) });
    }
  };

  return (
    <Screen edges={['bottom']}>
      {error ? <Alert text={error} /> : null}
      {loading ? <Loading /> : null}
      {data ? (
        <>
          <View style={s.intro}>
            <View style={s.spark}>
              <Icon name="auto-awesome" size={22} color={colors.limeInk} />
            </View>
            <View style={{ flex: 1 }}>
              <Text style={styles.h3}>Ask about our policies</Text>
              <Text style={styles.muted}>
                Answers come only from {data.policies === 1 ? 'the 1 policy document' : `the ${data.policies} policy documents`} HR has added, with the quotes they rely on.
              </Text>
            </View>
          </View>
          {data.unavailable ? <Alert tone="info" text={data.unavailable} /> : null}

          <Field
            label="Your question"
            value={question}
            onChangeText={setQuestion}
            multiline
            maxLength={500}
            placeholder="How many days of annual leave do I get in my first year?"
            error={errors.question}
          />
          {errors.form ? <Alert text={errors.form} /> : null}
          <Button icon="send" label="Ask" onPress={() => void ask()} busy={busy} disabled={!!data.unavailable || question.trim().length < 5} />
          {data.cap ? <Text style={[styles.muted, { textAlign: 'center' }]}>{data.used} of {data.cap} questions used this month</Text> : null}

          {answer ? <AnswerCard answer={answer} /> : null}

          {data.recent.length ? (
            <View style={{ gap: 8 }}>
              <SectionTitle title="Asked before" />
              {data.recent.map((r) => (
                <Pressable key={r.id} accessibilityRole="button" onPress={() => void openPast(r.id)} style={s.past}>
                  <Icon name="history" size={18} color={colors.ink3} />
                  <Text style={[styles.bodySm, { flex: 1, color: colors.ink }]} numberOfLines={2}>
                    {r.question}
                  </Text>
                  <Text style={[styles.muted, { fontSize: 12 }]}>{ago(r.created_at)}</Text>
                </Pressable>
              ))}
            </View>
          ) : null}
        </>
      ) : null}
    </Screen>
  );
}

function AnswerCard({ answer: a }: { answer: Answer }) {
  if (!a.found && !a.answer) {
    return <Alert tone="info" text="None of the policies HR has added covers that. Ask HR directly." />;
  }
  if (a.status === 'refused') {
    return <Alert tone="warning" text={a.message ?? "The assistant couldn't answer this."} />;
  }
  return (
    <Card>
      <Text style={[styles.muted, { fontSize: 12 }]}>{a.question}</Text>
      {a.status === 'unverified' ? (
        <Alert tone="warning" text="This answer couldn't be checked against the policies. Read the policies themselves before relying on it." />
      ) : null}
      <Text style={[styles.body, { color: colors.ink }]}>{a.answer}</Text>
      {a.dropped ? (
        <Text style={styles.muted}>
          {a.dropped === 1 ? "1 quote couldn't be matched to its source and was removed." : `${a.dropped} quotes couldn't be matched to their sources and were removed.`}
        </Text>
      ) : null}
      {a.citations?.length ? (
        <View style={{ gap: 8 }}>
          <View style={styles.row}>
            <Text style={styles.overline}>SOURCES</Text>
            <Badge tone="success" label="Quotes checked" />
          </View>
          {a.citations.map((c, i) => (
            <View key={i} style={s.quote}>
              <Text style={[styles.label, { fontSize: 12, color: colors.ink2 }]}>{c.label}</Text>
              <Text style={[styles.bodySm, { fontStyle: 'italic', color: colors.ink }]}>“{c.quote}”</Text>
            </View>
          ))}
        </View>
      ) : null}
    </Card>
  );
}

const s = StyleSheet.create({
  intro: { flexDirection: 'row', gap: 12, alignItems: 'center' },
  spark: { width: 44, height: 44, borderRadius: radius.md, backgroundColor: colors.limeContainer, alignItems: 'center', justifyContent: 'center' },
  past: { flexDirection: 'row', alignItems: 'center', gap: 10, padding: 12, borderRadius: radius.md, backgroundColor: colors.surface },
  quote: { padding: 12, borderRadius: radius.md, backgroundColor: colors.sunken, borderLeftWidth: 3, borderLeftColor: colors.iris, gap: 4 },
});
