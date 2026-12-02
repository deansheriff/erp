/** One claim or advance: its lines and receipts, where it is in approval, and cancel. */

import { useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { Text, View } from 'react-native';

import { Alert, Badge, Button, Card, ListRow, Loading, Screen, styles } from '../../components/ui';
import { messageOf } from '../../lib/api';
import { statusOf, type ExpenseDoc } from '../../lib/expenses';
import { openAttachment } from '../../lib/files';
import { shortDay } from '../../lib/format';
import { money } from '../../lib/money';
import { useSession } from '../../lib/session';
import { useApi } from '../../lib/useApi';

export default function ExpenseScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api, server, token } = useSession();
  const { data, error, loading, reload } = useApi<ExpenseDoc>(`/expenses/${id}`);
  const [problem, setProblem] = useState<string | null>(null);

  const cancel = async () => {
    try {
      await api('POST', `/expenses/${id}/cancel`);
      await reload();
    } catch (e) {
      setProblem(messageOf(e));
    }
  };

  const open = async (url: string, name: string | null) => {
    if (!server || !token) return;
    try {
      await openAttachment(server, token, url, name ?? 'receipt');
    } catch {
      setProblem("The receipt couldn't be opened. Try again when you have signal.");
    }
  };

  const [tone, label] = data ? statusOf(data.status) : (['neutral', ''] as const);
  return (
    <Screen edges={['bottom']}>
      {error ? <Alert text={error} /> : null}
      {loading ? <Loading /> : null}
      {data ? (
        <>
          <Card>
            <View style={{ flexDirection: 'row', justifyContent: 'space-between', gap: 8 }}>
              <Text style={styles.overline}>{data.number}</Text>
              <Badge tone={tone} label={label} />
            </View>
            <Text style={styles.h2}>{data.title}</Text>
            <Text style={styles.display}>{money(data.total)}</Text>
            {data.status === 'submitted' && data.current_step ? <Text style={styles.muted}>With {data.current_step}</Text> : null}
            {data.paid_at ? <Text style={styles.muted}>Paid {shortDay(data.paid_at.slice(0, 10))}</Text> : null}
          </Card>
          {(data.flags ?? []).map((f) => (
            <Alert key={f} tone="warning" text={f} />
          ))}
          <View style={{ gap: 8 }}>
            {(data.lines ?? []).map((line) => (
              <ListRow
                key={line.id}
                icon={line.receipt_url ? 'receipt-long' : 'notes'}
                tone={line.receipt_url ? 'iris' : 'neutral'}
                title={`${line.category}: ${line.description}`}
                subtitle={`${shortDay(line.date)}${line.no_receipt_reason ? ` · no receipt: ${line.no_receipt_reason}` : ''}`}
                badge={<Text style={[styles.label, { fontWeight: '700' }]}>{money(line.amount)}</Text>}
                onPress={line.receipt_url ? () => void open(line.receipt_url as string, line.receipt_name) : undefined}
              />
            ))}
          </View>
          {(data.steps ?? []).filter((s) => s.note).map((s, i) => (
            <Alert key={i} tone={s.status === 'rejected' ? 'danger' : 'info'} text={`${s.decided_by ?? 'Approver'}: ${s.note}`} />
          ))}
          {problem ? <Alert text={problem} /> : null}
          {data.can_cancel ? <Button variant="danger" icon="close" label="Cancel this claim" onPress={() => void cancel()} /> : null}
          {data.status === 'returned' || data.status === 'draft' ? (
            <Text style={[styles.muted, { textAlign: 'center' }]}>Drafts and claims sent back to you are changed on the web.</Text>
          ) : null}
        </>
      ) : null}
    </Screen>
  );
}
