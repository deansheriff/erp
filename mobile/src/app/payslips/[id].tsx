/** One payslip (design: app.payslip): earnings, deductions and net pay as printed on the
 * PDF, the year so far, and the PDF itself. */

import { useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { Alert, Button, Card, Loading, Screen, styles } from '../../components/ui';
import { openAttachment } from '../../lib/files';
import { money } from '../../lib/money';
import { useSession } from '../../lib/session';
import { colors, radius } from '../../lib/theme';
import { useApi } from '../../lib/useApi';

type Row = { name: string; amount: string; detail: string | null };
type Payslip = {
  id: string;
  period: string;
  gross: string;
  net: string;
  pdf_url: string | null;
  days_paid: number;
  days_in_month: number;
  earnings: Row[];
  deductions: Row[];
  ytd: { taxable: string; paye: string };
};

export default function PayslipScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { server, token } = useSession();
  const { data, error, loading } = useApi<Payslip>(`/payslips/${id}`);
  const [problem, setProblem] = useState<string | null>(null);
  const deducted = data?.deductions.reduce((sum, d) => sum + Number(d.amount), 0) ?? 0;

  const pdf = async () => {
    if (!server || !token || !data?.pdf_url) return;
    try {
      await openAttachment(server, token, data.pdf_url, `payslip-${data.period}.pdf`);
    } catch {
      setProblem("The PDF couldn't be downloaded. Try again when you have signal.");
    }
  };

  return (
    <Screen edges={['bottom']}>
      {error ? <Alert text={error} /> : null}
      {loading ? <Loading /> : null}
      {data ? (
        <>
          <View style={s.hero}>
            <Text style={[styles.overline, { color: colors.onIris, opacity: 0.8 }]}>{data.period.toUpperCase()} · NET PAY</Text>
            <Text style={s.net}>{money(data.net)}</Text>
            {data.days_paid !== data.days_in_month ? (
              <Text style={{ color: colors.onIris, opacity: 0.85 }}>
                Paid for {data.days_paid} of {data.days_in_month} days
              </Text>
            ) : null}
          </View>
          <Section title="Earnings" rows={data.earnings} total={['Gross pay', data.gross]} />
          <Section title="Deductions" rows={data.deductions} total={['Total deductions', deducted.toFixed(2)]} />
          <Card style={{ gap: 6 }}>
            <Text style={styles.overline}>YEAR SO FAR</Text>
            <Line name="Taxable pay" amount={data.ytd.taxable} />
            <Line name="PAYE" amount={data.ytd.paye} />
          </Card>
          {problem ? <Alert text={problem} /> : null}
          {data.pdf_url ? <Button icon="picture-as-pdf" variant="secondary" label="Open the PDF" onPress={() => void pdf()} /> : null}
        </>
      ) : null}
    </Screen>
  );
}

function Section({ title, rows, total }: { title: string; rows: Row[]; total: [string, string] }) {
  return (
    <Card style={{ gap: 6 }}>
      <Text style={styles.overline}>{title.toUpperCase()}</Text>
      {rows.map((r, i) => (
        <Line key={`${r.name}-${i}`} name={r.name} detail={r.detail} amount={r.amount} />
      ))}
      <View style={s.total}>
        <Text style={[styles.label, { fontWeight: '700' }]}>{total[0]}</Text>
        <Text style={[styles.label, { fontWeight: '700' }]}>{money(total[1])}</Text>
      </View>
    </Card>
  );
}

function Line({ name, detail, amount }: { name: string; detail?: string | null; amount: string }) {
  return (
    <View style={s.line}>
      <View style={{ flex: 1 }}>
        <Text style={styles.label}>{name}</Text>
        {detail ? <Text style={[styles.muted, { fontSize: 12 }]}>{detail}</Text> : null}
      </View>
      <Text style={[styles.label, { fontVariant: ['tabular-nums'] }]}>{money(amount)}</Text>
    </View>
  );
}

const s = StyleSheet.create({
  hero: { padding: 20, borderRadius: radius.lg, backgroundColor: colors.iris, gap: 4 },
  net: { fontSize: 32, lineHeight: 40, fontWeight: '700', color: colors.onIris },
  line: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 4 },
  total: { flexDirection: 'row', justifyContent: 'space-between', paddingTop: 8, marginTop: 4, borderTopWidth: 1, borderTopColor: colors.line },
});
