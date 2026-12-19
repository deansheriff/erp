/** A task (design: app.task): its timeline, answering the agent's question or adding more,
 * carrying on past the step limit, cancelling, the drafts to correct and confirm or
 * discard (line items shown; edited on the web), and replies to copy or share. It
 * refreshes itself while the agent works. */

import * as Linking from 'expo-linking';
import { router, Stack, useLocalSearchParams } from 'expo-router';
import { useCallback, useEffect, useState } from 'react';
import {
  Alert as Confirm,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  RefreshControl,
  ScrollView,
  Share,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { DateField } from '../../components/DateField';
import { Alert, Badge, Button, Card, Field, Icon, Loading, SectionTitle, styles } from '../../components/ui';
import { DRAFT_STATUS, taskPathFor, type Draft, type DraftField, type Reply, type Task, type TaskEvent } from '../../lib/agents';
import { ApiError, messageOf } from '../../lib/api';
import { clockTime } from '../../lib/format';
import { useSession } from '../../lib/session';
import { colors, radius, shadow, tones } from '../../lib/theme';
import { useApi } from '../../lib/useApi';

export default function TaskScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api, server } = useSession();
  const { data, error, refreshing, reload, setData, loading } = useApi<Task>(`/agents/tasks/${id}`);
  const [text, setText] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const working = data?.task.working ?? false;
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(() => void api<Task>('GET', `/agents/tasks/${id}`).then(setData).catch(() => undefined), 3000);
    return () => clearInterval(timer);
  }, [working, api, id, setData]);

  const open = useCallback(
    (url: string) => {
      const inApp = taskPathFor(url);
      if (inApp) router.push(inApp);
      else if (server) void Linking.openURL(url.startsWith('http') ? url : `${server}${url}`);
    },
    [server],
  );

  /** Run an action that answers with the task; show its problem, if any. */
  const act = async (key: string, method: () => Promise<Task>) => {
    setBusy(key);
    setProblem(null);
    try {
      const next = await method();
      setData(next);
      if (next.problem) setProblem(next.confirmed ? `Confirmed ${next.confirmed}. ${next.problem}` : next.problem);
      return true;
    } catch (e) {
      setProblem(e instanceof ApiError && Object.keys(e.fields).length ? Object.values(e.fields)[0] : messageOf(e));
      return false;
    } finally {
      setBusy(null);
    }
  };

  const send = async () => {
    if (await act('send', () => api<Task>('POST', `/agents/tasks/${id}/reply`, { json: { text } }))) setText('');
  };

  const cancel = () =>
    Confirm.alert('Cancel this task?', 'Drafts still waiting are discarded.', [
      { text: 'Keep it', style: 'cancel' },
      { text: 'Cancel task', style: 'destructive', onPress: () => void act('cancel', () => api<Task>('POST', `/agents/tasks/${id}/cancel`)) },
    ]);

  if (loading) return <Loading />;
  const t = data?.task;
  return (
    <SafeAreaView style={styles.screen} edges={['bottom']}>
      <Stack.Screen
        options={{
          title: t?.number ?? 'Task',
          headerRight: () =>
            t?.can_cancel ? (
              <Pressable accessibilityRole="button" onPress={cancel} style={{ minHeight: 36, justifyContent: 'center', paddingHorizontal: 8 }}>
                <Text style={[styles.label, { color: colors.dangerText, fontWeight: '600' }]}>Cancel</Text>
              </Pressable>
            ) : null,
        }}
      />
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined} keyboardVerticalOffset={90}>
        <ScrollView
          contentContainerStyle={styles.content}
          keyboardShouldPersistTaps="handled"
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={reload} tintColor={colors.iris} />}
        >
          {error ? <Alert text={error} /> : null}
          {data && t ? (
            <>
              <View style={[styles.row, { flexWrap: 'wrap', gap: 8 }]}>
                <View style={s.chip}>
                  <Icon name="smart-toy" size={16} color={colors.iris} />
                  <Text style={[styles.label, { fontSize: 13 }]}>
                    {data.agent.name} — {data.agent.job}
                  </Text>
                </View>
                <Badge tone={t.badge.tone} label={t.badge.label} />
              </View>
              {problem ? <Alert text={problem} /> : null}

              {data.events.map((e) => (
                <Event key={e.id} event={e} agent={data.agent.name} onLink={open}>
                  {e.open && t.carry_on ? (
                    <View style={{ flexDirection: 'row', gap: 8 }}>
                      <View style={{ flex: 1 }}>
                        <Button label="Carry on" busy={busy === 'go'} onPress={() => void act('go', () => api<Task>('POST', `/agents/tasks/${id}/carry-on`, { json: { go_on: true } }))} />
                      </View>
                      <View style={{ flex: 1 }}>
                        <Button variant="secondary" label="Stop here" busy={busy === 'stop'} onPress={() => void act('stop', () => api<Task>('POST', `/agents/tasks/${id}/carry-on`, { json: { go_on: false } }))} />
                      </View>
                    </View>
                  ) : null}
                </Event>
              ))}
              {t.working ? (
                <View style={[styles.row, { gap: 8, paddingHorizontal: 4 }]} accessibilityRole="progressbar">
                  <View style={s.pulse} />
                  <Text style={styles.muted}>{t.checking_files ? 'Waiting for the photos to pass the virus check…' : `${data.agent.name} is working…`}</Text>
                </View>
              ) : null}

              {data.drafts.length ? (
                <View style={{ gap: 12 }}>
                  <SectionTitle title="Drafts" count={data.pending || undefined} />
                  {data.pending > 1 ? (
                    <Button icon="done-all" label={`Confirm all (${data.pending})`} busy={busy === 'all'} onPress={() => void act('all', () => api<Task>('POST', `/agents/tasks/${id}/confirm-all`))} />
                  ) : null}
                  {data.drafts.map((d) => (
                    <DraftCard key={d.id} draft={d} webUrl={t.web_url} onLink={open} onDone={setData} onReload={reload} />
                  ))}
                </View>
              ) : null}

              {data.replies.length ? (
                <View style={{ gap: 12 }}>
                  <SectionTitle title={data.replies.length === 1 ? 'Reply' : 'Replies'} />
                  {data.replies.map((r) => (
                    <ReplyCard key={r.position} reply={r} onLink={open} />
                  ))}
                </View>
              ) : null}
            </>
          ) : null}
        </ScrollView>
        {t?.composer ? (
          <View style={s.composer}>
            <TextInput
              value={text}
              onChangeText={setText}
              placeholder={t.composer === 'answer' ? 'Type your answer…' : 'Add more to this task…'}
              placeholderTextColor={colors.ink3}
              multiline
              maxLength={8000}
              style={s.input}
              accessibilityLabel={t.composer === 'answer' ? 'Your answer' : 'Add more to this task'}
            />
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={t.composer === 'answer' ? 'Answer' : 'Send'}
              disabled={!text.trim() || busy === 'send'}
              onPress={() => void send()}
              style={[s.send, !text.trim() ? { opacity: 0.45 } : null]}
            >
              <Icon name="send" size={19} color={colors.onIris} />
            </Pressable>
          </View>
        ) : null}
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

function Event({ event: e, agent, onLink, children }: { event: TaskEvent; agent: string; onLink: (url: string) => void; children?: React.ReactNode }) {
  if (e.kind === 'lookup') {
    return (
      <View style={[styles.row, { gap: 8, paddingHorizontal: 4 }]}>
        <Icon name={e.drafted ? 'edit' : 'search'} size={16} color={colors.ink3} />
        <Text style={[styles.muted, { flex: 1 }]}>{e.text}</Text>
      </View>
    );
  }
  if (e.kind === 'note') return <Text style={[styles.muted, { textAlign: 'center' }]}>{e.text}</Text>;
  if (e.kind === 'error') return <Alert text={e.text} />;
  const mine = e.kind === 'request' || e.kind === 'answer';
  const asking = e.kind === 'question';
  return (
    <Card style={{ ...(mine ? { backgroundColor: colors.irisTint, shadowOpacity: 0 } : null), ...(e.open ? { borderWidth: 2, borderColor: colors.ink } : null), gap: 8, padding: 16 }}>
      {asking ? (
        <Text style={styles.overline}>{`${agent} ${e.open ? 'needs your input' : 'asked'}`.toUpperCase()}</Text>
      ) : (
        <Text style={[styles.muted, { fontSize: 12 }]}>
          <Text style={{ fontWeight: '700', color: colors.ink }}>{mine ? 'You' : agent}</Text> · {clockTime(e.created_at)}
        </Text>
      )}
      <Text selectable style={[asking ? styles.h3 : styles.body, { color: colors.ink }]}>
        {e.text}
      </Text>
      {e.files.length ? (
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6 }}>
          {e.files.map((f) => (
            <View key={f.id} style={s.file}>
              <Icon name="image" size={15} color={colors.ink2} />
              <Text style={[styles.bodySm, { color: colors.ink }]} numberOfLines={1}>
                {f.name}
              </Text>
              <Badge tone={f.tone} label={f.state} />
            </View>
          ))}
        </View>
      ) : null}
      {e.links.length ? (
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6 }}>
          {e.links.map((l) => (
            <Pressable key={l.url} accessibilityRole="link" onPress={() => onLink(l.url)} style={s.link}>
              <Text style={[styles.label, { fontSize: 13 }]}>{l.label}</Text>
              <Icon name={taskPathFor(l.url) ? 'arrow-forward' : 'open-in-new'} size={15} color={colors.ink2} />
            </Pressable>
          ))}
        </View>
      ) : null}
      {children}
    </Card>
  );
}

function DraftCard({
  draft: d,
  webUrl,
  onLink,
  onDone,
  onReload,
}: {
  draft: Draft;
  webUrl: string;
  onLink: (url: string) => void;
  onDone: (task: Task) => void;
  onReload: () => Promise<void>;
}) {
  const { api } = useSession();
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries(d.fields.map((f) => [f.name, f.value])));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<'confirm' | 'discard' | null>(null);
  const pending = d.status === 'pending';
  const [tone, label] = DRAFT_STATUS[d.status];

  const decide = async (action: 'confirm' | 'discard') => {
    setBusy(action);
    setErrors({});
    try {
      const body = action === 'confirm' ? { json: { values } } : undefined;
      onDone(await api<Task>('POST', `/agents/drafts/${d.id}/${action}`, body));
    } catch (e) {
      setErrors(e instanceof ApiError && Object.keys(e.fields).length ? e.fields : { form: messageOf(e) });
      await onReload();
    } finally {
      setBusy(null);
    }
  };

  const suggested = d.fields.some((f) => f.suggested);
  return (
    <Card style={{ gap: 12, padding: 16 }}>
      <View style={[styles.row, { alignItems: 'flex-start', gap: 8 }]}>
        <View style={{ flex: 1, minWidth: 0 }}>
          <Text style={[styles.muted, { fontSize: 12 }]}>
            Draft {d.position} · {d.noun}
          </Text>
          <Text style={styles.h3}>{d.title}</Text>
        </View>
        <Badge tone={tone} label={label} />
      </View>
      {d.note ? <Alert tone="warning" text={d.note} /> : null}
      {suggested && pending ? <Text style={styles.hint}>{"Values marked Suggested are the agent's guesses. Check them before confirming."}</Text> : null}
      {d.error && pending && !errors.form ? <Alert text={d.error} /> : null}
      {errors.form ? <Alert text={errors.form} /> : null}

      {pending
        ? d.fields.map((f) => <FieldFor key={f.name} field={f} value={values[f.name] ?? ''} error={errors[f.name]} onChange={(v) => setValues({ ...values, [f.name]: v })} />)
        : d.fields
            .filter((f) => f.shown && !f.blank)
            .map((f) => (
              <View key={f.name} style={s.readRow}>
                <Text style={[styles.muted, { flex: 1 }]}>{f.label}</Text>
                <Text style={[styles.bodySm, { flex: 1.4, color: colors.ink, textAlign: 'right' }]}>{f.shown}</Text>
              </View>
            ))}

      {d.lines.map((table) => (
        <View key={table.name} style={{ gap: 6 }}>
          <Text style={styles.fieldLabel}>
            {table.label} · {table.rows.length}
          </Text>
          {table.rows.map((row, i) => (
            <View key={i} style={s.line}>
              <Text style={[styles.bodySm, { color: colors.ink, fontWeight: '600' }]}>{row[table.columns[0]?.name] || `Line ${i + 1}`}</Text>
              <Text style={[styles.muted, { fontSize: 12 }]}>
                {table.columns
                  .slice(1)
                  .filter((c) => row[c.name])
                  .map((c) => `${c.label}: ${row[c.name]}`)
                  .join(' · ')}
              </Text>
            </View>
          ))}
          {pending ? (
            <Pressable accessibilityRole="link" onPress={() => onLink(webUrl)} style={[styles.row, { gap: 4 }]}>
              <Text style={[styles.label, { textDecorationLine: 'underline' }]}>Edit lines on the web</Text>
              <Icon name="open-in-new" size={15} color={colors.ink2} />
            </Pressable>
          ) : null}
        </View>
      ))}

      {pending ? (
        <>
          {d.expires_in !== null ? <Text style={styles.hint}>{d.expires_in === 0 ? 'Expires today.' : `Expires in ${d.expires_in} day${d.expires_in === 1 ? '' : 's'}.`}</Text> : null}
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <View style={{ flex: 1 }}>
              <Button variant="secondary" label="Discard" busy={busy === 'discard'} onPress={() => void decide('discard')} />
            </View>
            <View style={{ flex: 1 }}>
              <Button icon="check" label="Confirm" busy={busy === 'confirm'} onPress={() => void decide('confirm')} />
            </View>
          </View>
        </>
      ) : d.status === 'confirmed' && d.link ? (
        <Button variant="ghost" icon="open-in-new" label="Open on the web" onPress={() => onLink(d.link ?? '')} />
      ) : null}
    </Card>
  );
}

function FieldFor({ field: f, value, error, onChange }: { field: DraftField; value: string; error?: string; onChange: (value: string) => void }) {
  const label = `${f.label}${f.required ? '' : ' (optional)'}`;
  const hint = f.blank ? 'Left for you to fill: the agent never sees it.' : f.hint || undefined;
  const tag = f.suggested ? <Badge tone="info" label="Suggested" /> : null;
  let input;
  if (f.kind === 'select' || f.kind === 'attachment') {
    input = <ChoiceField label={label} value={value} options={f.options} error={error} hint={hint} onChange={onChange} />;
  } else if (f.kind === 'date') {
    input = <DateField label={label} value={value} onChange={onChange} error={error} />;
  } else {
    input = (
      <Field
        label={label}
        value={value}
        onChangeText={onChange}
        error={error}
        hint={hint}
        multiline={f.kind === 'textarea'}
        keyboardType={f.kind === 'number' ? 'decimal-pad' : f.kind === 'email' ? 'email-address' : 'default'}
        autoCapitalize={f.kind === 'email' ? 'none' : 'sentences'}
        placeholder={f.blank ? 'Left for you to fill' : undefined}
      />
    );
  }
  return (
    <View style={{ gap: 4 }}>
      {tag}
      {input}
    </View>
  );
}

function ChoiceField({
  label,
  value,
  options,
  error,
  hint,
  onChange,
}: {
  label: string;
  value: string;
  options: { value: string; label: string }[];
  error?: string;
  hint?: string;
  onChange: (value: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState('');
  const chosen = options.find((o) => o.value === value)?.label ?? (value.startsWith('draft:') ? `The new record from draft ${value.split(':')[1]}` : value);
  const shown = options.filter((o) => o.label.toLowerCase().includes(q.trim().toLowerCase())).slice(0, 100);
  return (
    <View style={{ gap: 6 }}>
      <Text style={styles.fieldLabel}>{label}</Text>
      <Pressable accessibilityRole="button" accessibilityLabel={`${label}: ${chosen || 'not chosen'}`} onPress={() => setOpen(true)} style={[styles.input, s.choice, error ? { borderColor: colors.destructive } : null]}>
        <Text style={[styles.body, { flex: 1, color: chosen ? colors.ink : colors.ink3 }]} numberOfLines={1}>
          {chosen || 'Choose…'}
        </Text>
        <Icon name="expand-more" size={20} color={colors.ink3} />
      </Pressable>
      {error ? <Text style={styles.error}>{error}</Text> : hint ? <Text style={styles.hint}>{hint}</Text> : null}
      <Modal visible={open} transparent animationType="slide" onRequestClose={() => setOpen(false)}>
        <Pressable style={s.backdrop} onPress={() => setOpen(false)}>
          <Pressable style={s.sheet} onPress={() => undefined}>
            <Text style={styles.h3}>{label}</Text>
            {options.length > 8 ? <TextInput value={q} onChangeText={setQ} placeholder="Search" placeholderTextColor={colors.ink3} style={styles.input} accessibilityLabel="Search" /> : null}
            <ScrollView style={{ maxHeight: 380 }} keyboardShouldPersistTaps="handled">
              <Option label="None" on={!value} onPress={() => { onChange(''); setOpen(false); }} />
              {shown.map((o) => (
                <Option key={o.value} label={o.label} on={o.value === value} onPress={() => { onChange(o.value); setOpen(false); }} />
              ))}
            </ScrollView>
          </Pressable>
        </Pressable>
      </Modal>
    </View>
  );
}

function Option({ label, on, onPress }: { label: string; on: boolean; onPress: () => void }) {
  return (
    <Pressable accessibilityRole="radio" accessibilityState={{ checked: on }} onPress={onPress} style={s.option}>
      <Text style={[styles.body, { flex: 1, color: colors.ink, fontWeight: on ? '700' : '400' }]}>{label}</Text>
      {on ? <Icon name="check" size={18} color={colors.iris} /> : null}
    </Pressable>
  );
}

function ReplyCard({ reply: r, onLink }: { reply: Reply; onLink: (url: string) => void }) {
  const [body, setBody] = useState(r.body);
  return (
    <Card style={{ gap: 12, padding: 16 }}>
      <View style={[styles.row, { gap: 10 }]}>
        <View style={s.replyTile}>
          <Icon name="reply" size={18} color={colors.ink2} />
        </View>
        <View style={{ flex: 1, minWidth: 0 }}>
          <Text style={[styles.label, { fontWeight: '600' }]}>Reply to {r.recipient}</Text>
          <Text style={[styles.muted, { fontSize: 12 }]}>In {r.language} · nothing is sent from here</Text>
        </View>
      </View>
      <TextInput value={body} onChangeText={setBody} multiline style={[styles.input, s.replyBody]} accessibilityLabel={`The reply to ${r.recipient}`} />
      {r.figures.length ? (
        <View style={s.figures}>
          <Text style={[styles.label, { color: tones.warning.fg, fontWeight: '700' }]}>Figures to check</Text>
          {r.figures.map((f, i) => (
            <View key={i} style={[styles.row, { gap: 8 }]}>
              <Text style={[styles.bodySm, { flex: 1, color: colors.ink }]}>
                {f.label} — <Text style={{ fontWeight: '700' }}>{f.value}</Text>
              </Text>
              {f.link ? (
                <Pressable accessibilityRole="link" onPress={() => onLink(f.link ?? '')}>
                  <Text style={[styles.label, { textDecorationLine: 'underline', color: tones.warning.fg }]}>Check</Text>
                </Pressable>
              ) : null}
            </View>
          ))}
        </View>
      ) : null}
      {r.note ? <Text style={styles.hint}>{r.note}</Text> : null}
      <Button icon="content-copy" label="Copy or share reply" onPress={() => void Share.share({ message: body })} />
    </Card>
  );
}

const s = StyleSheet.create({
  chip: { flexDirection: 'row', alignItems: 'center', gap: 6, paddingHorizontal: 10, minHeight: 30, borderRadius: radius.pill, backgroundColor: colors.surface, ...shadow },
  pulse: { width: 8, height: 8, borderRadius: 4, backgroundColor: colors.ink },
  file: { flexDirection: 'row', alignItems: 'center', gap: 6, paddingHorizontal: 10, paddingVertical: 6, borderRadius: radius.md, backgroundColor: colors.surface, maxWidth: '100%' },
  link: { flexDirection: 'row', alignItems: 'center', gap: 4, paddingHorizontal: 12, minHeight: 36, borderRadius: radius.md, borderWidth: 1, borderColor: colors.line },
  readRow: { flexDirection: 'row', gap: 12, paddingVertical: 4 },
  line: { padding: 10, borderRadius: radius.md, backgroundColor: colors.sunken, gap: 2 },
  choice: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  backdrop: { flex: 1, backgroundColor: 'rgba(22,22,42,0.35)', justifyContent: 'flex-end' },
  sheet: { backgroundColor: colors.surface, borderTopLeftRadius: 20, borderTopRightRadius: 20, padding: 16, paddingBottom: 32, gap: 12 },
  option: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 48, paddingHorizontal: 4, borderBottomWidth: 1, borderBottomColor: colors.line },
  replyTile: { width: 36, height: 36, borderRadius: radius.md, backgroundColor: colors.sunken, alignItems: 'center', justifyContent: 'center' },
  replyBody: { minHeight: 200, textAlignVertical: 'top', paddingTop: 12 },
  figures: { padding: 12, gap: 8, borderRadius: radius.md, borderLeftWidth: 4, borderLeftColor: tones.warning.fg, backgroundColor: tones.warning.bg },
  composer: { flexDirection: 'row', alignItems: 'flex-end', gap: 8, padding: 10, borderTopWidth: 1, borderTopColor: colors.line, backgroundColor: colors.surface },
  input: { flex: 1, minHeight: 44, maxHeight: 140, paddingHorizontal: 14, paddingTop: 11, paddingBottom: 11, borderRadius: 22, backgroundColor: colors.sunken, color: colors.ink, fontSize: 15 },
  send: { width: 44, height: 44, borderRadius: 22, backgroundColor: colors.iris, alignItems: 'center', justifyContent: 'center' },
});
