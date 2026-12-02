/** My expenses (design: app.expenses): claims and advances with their status. Drafts,
 * advances and multi-line claims are made on the web; a quick claim from a receipt photo
 * is made here. */

import { router, Stack } from 'expo-router';
import { Pressable, Text } from 'react-native';

import { Alert, Badge, Button, Empty, ListRow, Loading, Screen, styles, Icon } from '../../components/ui';
import { statusOf, type ExpenseDoc } from '../../lib/expenses';
import { money } from '../../lib/money';
import { colors, radius } from '../../lib/theme';
import { useApi } from '../../lib/useApi';

export default function Expenses() {
  const { data, error, refreshing, reload, loading } = useApi<{ documents: ExpenseDoc[] }>('/expenses');

  return (
    <Screen edges={['bottom']} onRefresh={reload} refreshing={refreshing}>
      <Stack.Screen
        options={{
          headerRight: () => (
            <Pressable
              accessibilityRole="button"
              onPress={() => router.push('/expenses/new')}
              style={{ flexDirection: 'row', alignItems: 'center', gap: 4, minHeight: 36, paddingHorizontal: 12, borderRadius: radius.md, backgroundColor: colors.iris }}
            >
              <Icon name="add" size={18} color={colors.onIris} />
              <Text style={[styles.label, { color: colors.onIris, fontWeight: '600' }]}>Claim</Text>
            </Pressable>
          ),
        }}
      />
      {error ? <Alert text={error} /> : null}
      {loading ? <Loading /> : null}
      <Button icon="photo-camera" label="New claim from a receipt" onPress={() => router.push('/expenses/new')} />
      {data ? (
        data.documents.length ? (
          data.documents.map((d) => {
            const [tone, label] = statusOf(d.status);
            return (
              <ListRow
                key={d.id}
                icon={d.kind === 'advance' ? 'payments' : 'receipt-long'}
                tone={d.kind === 'advance' ? 'info' : 'iris'}
                title={d.title}
                subtitle={`${d.number} · ${money(d.total)}`}
                badge={<Badge tone={tone} label={label} />}
                onPress={() => router.push(`/expenses/${d.id}`)}
              />
            );
          })
        ) : (
          <Empty icon="receipt-long" title="No claims yet" text="Photograph a receipt to claim it back." />
        )
      ) : null}
    </Screen>
  );
}
