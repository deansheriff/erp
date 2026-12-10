/** A job (design: app.jobs): the role and applying, with details from the person's HR
 * record, the screening questions and an optional note (ADR 0040 17f). */

import { router, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { Text, View } from 'react-native';

import { Alert, Badge, Button, Card, Field, Loading, Screen, Segments, styles } from '../../components/ui';
import { ApiError, messageOf } from '../../lib/api';
import { shortDay } from '../../lib/format';
import { useSession } from '../../lib/session';
import { useApi } from '../../lib/useApi';

type Question = { id: string; text: string; kind: 'yes_no' | 'choice' | 'text' | 'number'; choices: string[]; required: boolean };
type Job = {
  id: string;
  title: string;
  department: string;
  location: string;
  employment_type: string;
  work_pattern: string;
  internal_only: boolean;
  closing_date: string | null;
  description: string;
  applied: boolean;
  can_apply: boolean;
  me: { name: string; position: string | null };
  questions: Question[];
};

/** The job's Markdown as plain lines: headings and bullets without their marks. */
function plain(markdown: string): string {
  return markdown
    .split('\n')
    .map((line) => line.replace(/^#+\s*/, '').replace(/^[-*]\s+/, '• ').replace(/\*\*(.+?)\*\*/g, '$1'))
    .join('\n');
}

export default function JobScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api } = useSession();
  const { data, error, loading } = useApi<Job>(id ? `/recruitment/jobs/${id}` : null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [note, setNote] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const send = async () => {
    setBusy(true);
    setErrors({});
    try {
      await api('POST', `/recruitment/jobs/${id}/apply`, { json: { answers, note } });
      router.back();
    } catch (e) {
      setErrors(e instanceof ApiError && Object.keys(e.fields).length ? e.fields : { form: messageOf(e) });
    } finally {
      setBusy(false);
    }
  };

  if (loading) return <Loading />;
  return (
    <Screen edges={['bottom']}>
      {error ? <Alert text={error} /> : null}
      {data ? (
        <>
          <View style={{ gap: 6 }}>
            <Text style={styles.h2}>{data.title}</Text>
            <Text style={styles.muted}>{[data.department, data.location, data.employment_type, data.work_pattern].filter(Boolean).join(' · ')}</Text>
            <View style={{ flexDirection: 'row', gap: 6, flexWrap: 'wrap' }}>
              {data.internal_only ? <Badge label="Internal" /> : null}
              <Badge tone={data.closing_date ? 'warning' : 'neutral'} label={data.closing_date ? `Closes ${shortDay(data.closing_date)}` : 'Open until filled'} />
            </View>
          </View>
          <Card>
            <Text style={styles.body}>{plain(data.description)}</Text>
          </Card>
          {data.applied ? (
            <Alert tone="success" text="You've applied. Its status is under Jobs → My applications." />
          ) : !data.can_apply ? (
            <Alert tone="info" text="You're the hiring manager for this job, so you can't apply for it." />
          ) : (
            <Card style={{ gap: 14 }}>
              <Text style={styles.h3}>Apply</Text>
              <View style={{ gap: 2 }}>
                <Text style={styles.label}>{data.me.name}</Text>
                {data.me.position ? <Text style={styles.muted}>{data.me.position}</Text> : null}
                <Text style={[styles.muted, { fontSize: 12 }]}>From your HR record</Text>
              </View>
              {errors.form ? <Alert text={errors.form} /> : null}
              {data.questions.map((q) => {
                const key = `q_${q.id}`;
                return q.kind === 'yes_no' || q.kind === 'choice' ? (
                  <View key={q.id} style={{ gap: 6 }}>
                    <Text style={styles.fieldLabel}>{q.text}{q.required ? ' *' : ''}</Text>
                    <Segments
                      value={answers[q.id] ?? ''}
                      onChange={(v) => setAnswers({ ...answers, [q.id]: v })}
                      options={(q.kind === 'yes_no' ? ['yes', 'no'] : q.choices).map((c) => ({ value: c, label: q.kind === 'yes_no' ? (c === 'yes' ? 'Yes' : 'No') : c }))}
                    />
                    {errors[key] ? <Text style={styles.error}>{errors[key]}</Text> : null}
                  </View>
                ) : (
                  <Field
                    key={q.id}
                    label={`${q.text}${q.required ? ' *' : ''}`}
                    value={answers[q.id] ?? ''}
                    onChangeText={(v) => setAnswers({ ...answers, [q.id]: v })}
                    keyboardType={q.kind === 'number' ? 'decimal-pad' : 'default'}
                    error={errors[key]}
                  />
                );
              })}
              <Field label="A note to HR (optional)" value={note} onChangeText={setNote} multiline maxLength={2000} error={errors.note} />
              <Text style={[styles.muted, { fontSize: 12 }]}>Only HR and the hiring manager see your application. Your manager isn't told.</Text>
              <Button label="Send application" icon="send" busy={busy} onPress={() => void send()} />
            </Card>
          )}
        </>
      ) : null}
    </Screen>
  );
}
