/** Post an announcement (design: app.announcement_new): title, text, who it's for within
 * my scope, and whether people must acknowledge it. Attachments are added on the web. */

import { router } from 'expo-router';
import { useState } from 'react';
import { Pressable, StyleSheet, Switch, Text, View } from 'react-native';

import { Alert, Button, Field, Icon, Loading, Screen, Segments, styles } from '../../components/ui';
import { ApiError, messageOf } from '../../lib/api';
import { useSession } from '../../lib/session';
import { colors, radius } from '../../lib/theme';
import { useApi } from '../../lib/useApi';

type Choice = { id: string; name: string };
type Audience = { everyone: boolean; departments: Choice[]; branches: Choice[] };

export default function NewAnnouncement() {
  const { api } = useSession();
  const choices = useApi<Audience>('/announcements/audience');
  const [title, setTitle] = useState('');
  const [body, setBody] = useState('');
  const [audience, setAudience] = useState<'everyone' | 'chosen'>('everyone');
  const [departments, setDepartments] = useState<string[]>([]);
  const [branches, setBranches] = useState<string[]>([]);
  const [ack, setAck] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const everyone = choices.data?.everyone ?? false;
  const effective = everyone ? audience : 'chosen';

  const toggle = (list: string[], set: (v: string[]) => void, id: string) =>
    set(list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);

  const post = async () => {
    setBusy(true);
    setErrors({});
    try {
      const result = await api<{ id: string }>('POST', '/announcements', {
        json: {
          title,
          body,
          audience: effective,
          department_ids: effective === 'chosen' ? departments : [],
          branch_ids: effective === 'chosen' ? branches : [],
          requires_ack: ack,
        },
      });
      router.replace(`/announcements/${result.id}`);
    } catch (e) {
      setErrors(e instanceof ApiError && Object.keys(e.fields).length ? e.fields : { form: messageOf(e) });
    } finally {
      setBusy(false);
    }
  };

  if (choices.loading) return <Loading />;
  if (choices.error) {
    return (
      <Screen edges={['bottom']}>
        <Alert text={choices.error} />
      </Screen>
    );
  }

  return (
    <Screen edges={['bottom']}>
      <Field label="Title" value={title} onChangeText={setTitle} maxLength={200} error={errors.title} />
      <Field label="Message" value={body} onChangeText={setBody} multiline error={errors.body} />

      <View style={{ gap: 10 }}>
        <Text style={styles.label}>Who it's for</Text>
        {everyone ? (
          <Segments
            value={audience}
            onChange={setAudience}
            options={[
              { value: 'everyone', label: 'Everyone' },
              { value: 'chosen', label: 'Chosen' },
            ]}
          />
        ) : null}
        {effective === 'chosen' ? (
          <View style={{ gap: 12 }}>
            <Chips title="Departments" items={choices.data?.departments ?? []} chosen={departments} onToggle={(id) => toggle(departments, setDepartments, id)} />
            {choices.data?.branches.length ? (
              <Chips title="Branches" items={choices.data.branches} chosen={branches} onToggle={(id) => toggle(branches, setBranches, id)} />
            ) : null}
            <Text style={styles.muted}>
              {everyone ? 'You can address anyone in the organisation.' : 'You can address your own departments and those under them.'} A department includes the departments under it.
            </Text>
          </View>
        ) : null}
        {errors.audience ? <Text style={styles.error}>{errors.audience}</Text> : null}
      </View>

      <View style={s.ack}>
        <View style={{ flex: 1 }}>
          <Text style={[styles.label, { fontWeight: '600' }]}>Ask people to acknowledge it</Text>
          <Text style={styles.muted}>You'll see who has and hasn't.</Text>
        </View>
        <Switch value={ack} onValueChange={setAck} trackColor={{ true: colors.iris, false: colors.line }} thumbColor={colors.surface} accessibilityLabel="Ask people to acknowledge it" />
      </View>

      <Text style={styles.muted}>To attach a file, post it from the web.</Text>
      {errors.form ? <Alert text={errors.form} /> : null}
      <Button icon="send" label="Post" onPress={post} busy={busy} disabled={!title.trim() || !body.trim()} />
    </Screen>
  );
}

function Chips({ title, items, chosen, onToggle }: { title: string; items: Choice[]; chosen: string[]; onToggle: (id: string) => void }) {
  return (
    <View style={{ gap: 6 }}>
      <Text style={styles.overline}>{title.toUpperCase()}</Text>
      <View style={s.chips}>
        {items.map((i) => {
          const on = chosen.includes(i.id);
          return (
            <Pressable
              key={i.id}
              accessibilityRole="checkbox"
              accessibilityState={{ checked: on }}
              onPress={() => onToggle(i.id)}
              style={[s.chip, on ? { backgroundColor: colors.irisTint, borderColor: colors.iris } : null]}
            >
              {on ? <Icon name="check" size={16} color={colors.iris} /> : null}
              <Text style={[styles.label, { color: on ? colors.iris : colors.ink }]}>{i.name}</Text>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

const s = StyleSheet.create({
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
    minHeight: 40,
    paddingHorizontal: 14,
    borderRadius: radius.pill,
    borderWidth: 1,
    borderColor: colors.line,
    backgroundColor: colors.surface,
  },
  ack: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 16, borderRadius: radius.md, backgroundColor: colors.sunken },
});
