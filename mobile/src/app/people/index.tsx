/** People (design: app.directory): search colleagues by name, position or email. */

import { router } from 'expo-router';
import { useEffect, useState } from 'react';
import { FlatList, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { Alert, Empty, Icon, Loading, styles } from '../../components/ui';
import { messageOf } from '../../lib/api';
import { useSession } from '../../lib/session';
import { colors, radius, shadow } from '../../lib/theme';

export type Colleague = {
  id: string;
  user_id: string | null;
  name: string;
  initials: string;
  position: string | null;
  acting: boolean;
  department: string | null;
  branch: string | null;
  work_email: string | null;
};
type Page = { people: Colleague[]; total: number; page: number; pages: number };

export default function People() {
  const { api } = useSession();
  const [q, setQ] = useState('');
  const [people, setPeople] = useState<Colleague[] | null>(null);
  const [page, setPage] = useState({ page: 1, pages: 1, total: 0 });
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const timer = setTimeout(() => {
      api<Page>('GET', `/people?q=${encodeURIComponent(q.trim())}`)
        .then((r) => {
          setPeople(r.people);
          setPage({ page: r.page, pages: r.pages, total: r.total });
          setError(null);
        })
        .catch((e) => setError(messageOf(e)));
    }, 300);
    return () => clearTimeout(timer);
  }, [api, q]);

  const more = async () => {
    if (page.page >= page.pages || !people) return;
    try {
      const r = await api<Page>('GET', `/people?q=${encodeURIComponent(q.trim())}&page=${page.page + 1}`);
      setPeople([...people, ...r.people]);
      setPage({ page: r.page, pages: r.pages, total: r.total });
    } catch {
      // Keep what's shown.
    }
  };

  return (
    <SafeAreaView style={styles.screen} edges={['bottom']}>
      <FlatList
        data={people ?? []}
        keyExtractor={(p) => p.id}
        contentContainerStyle={[styles.content, { gap: 10 }]}
        keyboardShouldPersistTaps="handled"
        onEndReached={more}
        onEndReachedThreshold={0.4}
        ListHeaderComponent={
          <View style={{ gap: 12, marginBottom: 4 }}>
            <View style={s.search}>
              <Icon name="search" size={20} color={colors.ink3} />
              <TextInput
                value={q}
                onChangeText={setQ}
                placeholder="Search by name, position or email"
                placeholderTextColor={colors.ink3}
                style={[styles.body, { flex: 1 }]}
                autoCorrect={false}
                accessibilityLabel="Search people"
                returnKeyType="search"
              />
            </View>
            {people ? <Text style={styles.muted}>{page.total === 1 ? '1 person' : `${page.total} people`}</Text> : null}
            {error ? <Alert text={error} /> : null}
            {!people && !error ? <Loading /> : null}
          </View>
        }
        ListEmptyComponent={people ? <Empty icon="person-search" title="Nobody found" text="Try part of a name or a job title." /> : undefined}
        renderItem={({ item }) => (
          <Pressable accessibilityRole="button" onPress={() => router.push(`/people/${item.id}`)} style={({ pressed }) => [s.row, pressed ? { opacity: 0.9 } : null]}>
            <View style={s.avatar}>
              <Text style={[styles.h3, { color: colors.iris }]}>{item.initials}</Text>
            </View>
            <View style={{ flex: 1, minWidth: 0 }}>
              <Text style={styles.h3} numberOfLines={1}>
                {item.name}
              </Text>
              <Text style={styles.muted} numberOfLines={1}>
                {[item.position ? `${item.position}${item.acting ? ' (acting)' : ''}` : null, item.department].filter(Boolean).join(' · ') || 'No position'}
              </Text>
            </View>
            <Icon name="chevron-right" size={18} color={colors.ink3} />
          </Pressable>
        )}
      />
    </SafeAreaView>
  );
}

const s = StyleSheet.create({
  search: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 48, paddingHorizontal: 14, borderRadius: radius.md, backgroundColor: colors.surface, ...shadow },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 14, borderRadius: radius.md, backgroundColor: colors.surface, ...shadow },
  avatar: { width: 44, height: 44, borderRadius: 22, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
});
