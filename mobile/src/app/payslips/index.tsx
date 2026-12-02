/** Payslips (design: app.payslips): by month, newest first, and tax certificates. */

import { router } from 'expo-router';
import { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { Alert, Empty, ListRow, Loading, Screen, SectionTitle, styles } from '../../components/ui';
import { openAttachment } from '../../lib/files';
import { money } from '../../lib/money';
import { useSession } from '../../lib/session';
import { colors, radius, shadow } from '../../lib/theme';
import { useApi } from '../../lib/useApi';

type Slip = { id: string; period: string; paid_at: string | null; gross: string; net: string; pdf_url: string | null };
type Payslips = { payslips: Slip[]; certificate_years: { year: number; pdf_url: string }[] };

export default function Payslips() {
  const { server, token } = useSession();
  const { data, error, refreshing, reload, loading } = useApi<Payslips>('/payslips');
  const [problem, setProblem] = useState<string | null>(null);
  const latest = data?.payslips[0];

  const certificate = async (year: number, url: string) => {
    if (!server || !token) return;
    try {
      await openAttachment(server, token, url, `tax-certificate-${year}.pdf`);
    } catch {
      setProblem("The certificate couldn't be downloaded. Try again when you have signal.");
    }
  };

  return (
    <Screen edges={['bottom']} onRefresh={reload} refreshing={refreshing}>
      {error ? <Alert text={error} /> : null}
      {problem ? <Alert text={problem} /> : null}
      {loading ? <Loading /> : null}
      {data ? (
        data.payslips.length ? (
          <>
            {latest ? (
              <View style={s.hero}>
                <Text style={[styles.overline, { color: colors.onIris, opacity: 0.8 }]}>{latest.period.toUpperCase()} · NET PAY</Text>
                <Text style={s.net}>{money(latest.net)}</Text>
                <Text style={{ color: colors.onIris, opacity: 0.85 }}>Gross {money(latest.gross)}</Text>
              </View>
            ) : null}
            <View style={{ gap: 10 }}>
              <SectionTitle title="By month" />
              {data.payslips.map((slip) => (
                <ListRow
                  key={slip.id}
                  icon="receipt"
                  tone="iris"
                  title={slip.period}
                  subtitle={`Net ${money(slip.net)} · gross ${money(slip.gross)}`}
                  onPress={() => router.push(`/payslips/${slip.id}`)}
                />
              ))}
            </View>
          </>
        ) : (
          <Empty icon="receipt" title="No payslips yet" text="Your payslips appear here once payroll is paid." />
        )
      ) : null}
      {data?.certificate_years.length ? (
        <View style={{ gap: 10 }}>
          <SectionTitle title="Tax certificates" />
          {data.certificate_years.map((c) => (
            <ListRow key={c.year} icon="description" tone="neutral" title={`${c.year} tax certificate`} subtitle="PDF" onPress={() => void certificate(c.year, c.pdf_url)} />
          ))}
        </View>
      ) : null}
    </Screen>
  );
}

const s = StyleSheet.create({
  hero: { padding: 20, borderRadius: radius.lg, backgroundColor: colors.iris, gap: 4, ...shadow },
  net: { fontSize: 32, lineHeight: 40, fontWeight: '700', color: colors.onIris },
});
