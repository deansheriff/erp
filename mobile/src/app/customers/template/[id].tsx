/** Send a WhatsApp template (design: app.customer_template): how to write again once a
 * customer has been quiet for 24 hours. Choose one, fill in its blanks, check it, send. */

import { router, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { Alert as SystemAlert, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';

import { Alert, Badge, Button, Card, Field, Icon, Loading, Screen, styles } from '../../../components/ui';
import { ApiError, messageOf } from '../../../lib/api';
import { outline, preview, SEND_TIMEOUT_MS, sendProblem, type ChatPoll, type OpenChat, type Template } from '../../../lib/conversations';
import { useSession } from '../../../lib/session';
import { colors, radius } from '../../../lib/theme';
import { useApi } from '../../../lib/useApi';

export default function SendTemplate() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api } = useSession();
  const found = useApi<{ templates: Template[] }>(`/conversations/${id}/templates`);
  const poll = useApi<ChatPoll>(`/conversations/${id}`);
  const chat = poll.data?.changed ? poll.data : null;
  const [chosen, setChosen] = useState<string | null>(null);
  const [q, setQ] = useState('');
  const [values, setValues] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const templates = found.data?.templates ?? [];
  const template = templates.find((t) => t.id === chosen);
  const twice = (t: Template) => templates.filter((x) => x.title === t.title).length > 1;
  const needle = q.trim().toLowerCase();
  const shown = templates.filter((t) => !needle || `${t.title} ${t.body}`.toLowerCase().includes(needle));

  const choose = (next: string | null) => {
    setChosen(next);
    setValues({});
    setErrors({});
  };

  const send = async () => {
    if (!template || busy) return;
    setBusy(true);
    setErrors({});
    try {
      const sent = await api<OpenChat>('POST', `/conversations/${id}/template`, { json: { template_id: template.id, values } }, SEND_TIMEOUT_MS);
      if (sent.warning) SystemAlert.alert('Sent', sent.warning);
      router.back();
    } catch (e) {
      const unsure = sendProblem(e);
      const fields = e instanceof ApiError ? e.fields : {};
      const known = template.blanks.some((b) => fields[b.field]);
      setErrors(known ? { ...fields, form: 'Not sent. Fill in the blanks marked above.' } : { form: unsure ?? `Not sent. ${Object.values(fields)[0] ?? messageOf(e)}` });
    } finally {
      setBusy(false);
    }
  };

  const problem = found.error ?? poll.error;
  if (!problem && (!found.data || !chat)) return <Loading />;
  return (
    <Screen edges={['bottom']}>
      {problem ? <Alert text={problem} /> : null}
      {chat ? (
        <Text style={[styles.muted, { marginBottom: -8 }]} numberOfLines={1}>
          {chat.name} · {chat.channel_label}
        </Text>
      ) : null}
      {chat && chat.reply.window_closed ? (
        <Alert tone="warning" icon="schedule" text={`${chat.name} last wrote more than 24 hours ago. Send an approved template to write to them again.`} />
      ) : null}

      {found.data && !templates.length ? <Text style={styles.bodySm}>No templates are switched on for this inbox. Ask your administrator, or use a private note.</Text> : null}

      {templates.length && !template ? (
        <View style={{ gap: 10 }}>
          <View style={s.search}>
            <Icon name="search" size={20} color={colors.ink3} />
            <TextInput value={q} onChangeText={setQ} placeholder="Search templates" placeholderTextColor={colors.ink3} style={[styles.body, { flex: 1 }]} accessibilityLabel="Search templates" autoCorrect={false} />
          </View>
          {shown.map((t) => (
            <Pressable key={t.id} accessibilityRole="button" onPress={() => choose(t.id)} style={({ pressed }) => [styles.listRow, { alignItems: 'flex-start' }, pressed ? { backgroundColor: colors.sunken } : null]}>
              <View style={{ flex: 1, minWidth: 0, gap: 2 }}>
                <Text style={[styles.label, { fontWeight: '600' }]}>{t.title}</Text>
                <Text style={styles.muted} numberOfLines={2}>
                  {outline(t)}
                </Text>
                <Tags template={t} language={twice(t)} />
              </View>
              <Icon name="chevron-right" size={20} color={colors.ink3} />
            </Pressable>
          ))}
          {!shown.length ? <Text style={styles.muted}>No template matches.</Text> : null}
        </View>
      ) : null}

      {template && chat ? (
        <>
          <Card style={{ flexDirection: 'row', alignItems: 'center', padding: 16 }}>
            <View style={{ flex: 1, minWidth: 0 }}>
              <Text style={styles.h3}>{template.title}</Text>
              <Tags template={template} language={twice(template)} />
            </View>
            <Pressable accessibilityRole="button" accessibilityLabel="Change the template" onPress={() => choose(null)} style={s.change}>
              <Text style={[styles.label, { fontWeight: '600' }]}>Change</Text>
            </Pressable>
          </Card>
          {template.blanks.length ? (
            <View style={{ gap: 16 }}>
              {template.blanks.map((b) => (
                <Field
                  key={b.field}
                  label={b.label}
                  value={values[b.field] ?? ''}
                  onChangeText={(v) => setValues((now) => ({ ...now, [b.field]: v }))}
                  maxLength={300}
                  error={errors[b.field]}
                  hint={b.example ? `Example: ${b.example}` : b.around ? `Goes here: “${b.around}”` : undefined}
                />
              ))}
            </View>
          ) : null}
          <View style={{ gap: 8 }}>
            <Text style={styles.fieldLabel}>What the customer sees</Text>
            <View style={s.preview}>
              {template.header.length ? <Text style={[styles.bodySm, { color: colors.ink, fontWeight: '700' }]}>{preview(template.header, values, template.blanks)}</Text> : null}
              <Text style={[styles.bodySm, { color: colors.ink }]}>{preview(template.pieces, values, template.blanks)}</Text>
              {template.footer ? <Text style={styles.muted}>{template.footer}</Text> : null}
              {template.buttons.map((b) => (
                <View key={b} style={s.fake}>
                  <Text style={styles.label}>{b}</Text>
                </View>
              ))}
            </View>
          </View>
          {errors.form ? <Alert text={errors.form} /> : null}
          <View style={{ gap: 10 }}>
            <Button label="Send template" onPress={() => void send()} busy={busy} />
            <Text style={[styles.muted, { textAlign: 'center' }]}>
              Sent as {chat.reply.sender} on {chat.channel_label}
            </Text>
          </View>
        </>
      ) : null}
    </Screen>
  );
}

function Tags({ template, language }: { template: Template; language: boolean }) {
  return (
    <View style={{ flexDirection: 'row', gap: 6, marginTop: 4 }}>
      <Badge label={template.category} />
      {language ? <Badge label={template.language} /> : null}
    </View>
  );
}

const s = StyleSheet.create({
  search: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 44, paddingHorizontal: 14, borderRadius: radius.md, backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.line },
  change: { minHeight: 44, paddingHorizontal: 12, justifyContent: 'center' },
  preview: { gap: 8, padding: 16, borderRadius: 16, borderTopLeftRadius: 5, backgroundColor: colors.sunken, borderWidth: 1, borderColor: colors.line },
  fake: { alignItems: 'center', paddingVertical: 8, borderRadius: 10, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface },
});
