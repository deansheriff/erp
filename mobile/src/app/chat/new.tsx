/** New chat (design: app.chat_new): a direct message to one person, or a new group with
 * a name and the people in it. */

import { router } from 'expo-router';
import { useState } from 'react';
import { FlatList, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { Alert, Button, Field, Icon, Loading, Segments, styles } from '../../components/ui';
import { ApiError, messageOf } from '../../lib/api';
import { initials } from '../../lib/format';
import { useSession } from '../../lib/session';
import { colors, radius, shadow } from '../../lib/theme';
import { useApi } from '../../lib/useApi';

type Person = { user_id: string; name: string; email: string };

export default function NewChat() {
  const { api } = useSession();
  const { data, error, loading } = useApi<{ people: Person[] }>('/chat/people');
  const [mode, setMode] = useState<'direct' | 'group'>('direct');
  const [q, setQ] = useState('');
  const [chosen, setChosen] = useState<string[]>([]);
  const [title, setTitle] = useState('');
  const [problem, setProblem] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const needle = q.trim().toLowerCase();
  const people = (data?.people ?? []).filter((p) => !needle || p.name.toLowerCase().includes(needle) || p.email.toLowerCase().includes(needle));

  const direct = async (p: Person) => {
    setBusy(true);
    try {
      const { id } = await api<{ id: string }>('POST', '/chat/direct', { json: { user_id: p.user_id } });
      router.replace(`/chat/${id}`);
    } catch (e) {
      setProblem({ form: messageOf(e) });
    } finally {
      setBusy(false);
    }
  };

  const group = async () => {
    setBusy(true);
    setProblem({});
    try {
      const { id } = await api<{ id: string }>('POST', '/chat/groups', { json: { title, member_ids: chosen } });
      router.replace(`/chat/${id}`);
    } catch (e) {
      setProblem(e instanceof ApiError && Object.keys(e.fields).length ? e.fields : { form: messageOf(e) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <SafeAreaView style={styles.screen} edges={['bottom']}>
      <FlatList
        data={people}
        keyExtractor={(p) => p.user_id}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={[styles.content, { gap: 8 }]}
        ListHeaderComponent={
          <View style={{ gap: 12, marginBottom: 4 }}>
            <Segments
              value={mode}
              onChange={(m) => {
                setMode(m);
                setChosen([]);
              }}
              options={[
                { value: 'direct', label: 'Direct message' },
                { value: 'group', label: 'New group' },
              ]}
            />
            {mode === 'group' ? (
              <Field label="Group name" value={title} onChangeText={setTitle} maxLength={120} placeholder="Month-end close" error={problem.title} />
            ) : null}
            <View style={s.search}>
              <Icon name="search" size={20} color={colors.ink3} />
              <TextInput value={q} onChangeText={setQ} placeholder="Search people" placeholderTextColor={colors.ink3} style={[styles.body, { flex: 1 }]} accessibilityLabel="Search people" />
            </View>
            {error ? <Alert text={error} /> : null}
            {problem.form || problem.member_ids ? <Alert text={problem.form ?? problem.member_ids} /> : null}
            {loading ? <Loading /> : null}
          </View>
        }
        renderItem={({ item }) => {
          const on = chosen.includes(item.user_id);
          return (
            <Pressable
              accessibilityRole={mode === 'group' ? 'checkbox' : 'button'}
              accessibilityState={mode === 'group' ? { checked: on } : undefined}
              disabled={busy}
              onPress={() =>
                mode === 'direct'
                  ? void direct(item)
                  : setChosen(on ? chosen.filter((x) => x !== item.user_id) : [...chosen, item.user_id])
              }
              style={[s.row, on ? { borderColor: colors.iris, backgroundColor: colors.irisTint } : null]}
            >
              <View style={s.avatar}>
                <Text style={[styles.h3, { color: colors.iris, fontSize: 14 }]}>{initials(item.name)}</Text>
              </View>
              <View style={{ flex: 1, minWidth: 0 }}>
                <Text style={styles.h3} numberOfLines={1}>
                  {item.name}
                </Text>
                <Text style={styles.muted} numberOfLines={1}>
                  {item.email}
                </Text>
              </View>
              <Icon name={mode === 'group' ? (on ? 'check-circle' : 'radio-button-unchecked') : 'chat-bubble-outline'} size={22} color={on ? colors.iris : colors.ink3} />
            </Pressable>
          );
        }}
        ListFooterComponent={
          mode === 'group' ? (
            <View style={{ marginTop: 8 }}>
              <Button icon="group-add" label={`Create group${chosen.length ? ` with ${chosen.length}` : ''}`} onPress={() => void group()} busy={busy} disabled={!title.trim() || !chosen.length} />
            </View>
          ) : undefined
        }
      />
    </SafeAreaView>
  );
}

const s = StyleSheet.create({
  search: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 44, paddingHorizontal: 14, borderRadius: radius.md, backgroundColor: colors.surface, ...shadow },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 12, borderRadius: radius.md, borderWidth: 1, borderColor: 'transparent', backgroundColor: colors.surface, ...shadow },
  avatar: { width: 40, height: 40, borderRadius: 20, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
});
