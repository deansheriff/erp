/** Jobs (design: app.jobs, ADR 0040 17f): open jobs, internal-only ones included, and the
 * person's own applications with a simple status and Withdraw. */

import { router, useFocusEffect } from 'expo-router';
import { useCallback, useState } from 'react';
import { View } from 'react-native';

import { Alert, Badge, Button, Card, Empty, ListRow, Loading, Screen, Segments } from '../../components/ui';
import { type Tone } from '../../lib/theme';
import { messageOf } from '../../lib/api';
import { shortDay } from '../../lib/format';
import { useSession } from '../../lib/session';
import { useApi } from '../../lib/useApi';

type Job = {
  id: string;
  title: string;
  department: string;
  location: string;
  employment_type: string;
  internal_only: boolean;
  closing_date: string | null;
  applied: boolean;
};
type Mine = { id: string; job_title: string; applied_at: string; status: string; status_label: string; can_withdraw: boolean };
type Jobs = { jobs: Job[]; applications: Mine[] };

const TONES: Record<string, Tone> = {
  applied: 'info',
  in_progress: 'info',
  not_progressed: 'neutral',
  offer: 'success',
  hired: 'success',
  withdrawn: 'neutral',
};

export default function JobsScreen() {
  const { api } = useSession();
  const { data, error, refreshing, reload, loading } = useApi<Jobs>('/recruitment/jobs');
  const [tab, setTab] = useState<'open' | 'mine'>('open');
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  useFocusEffect(
    useCallback(() => {
      void reload();
    }, [reload]),
  );

  const withdraw = async (id: string) => {
    setBusy(id);
    setProblem(null);
    try {
      await api('POST', `/recruitment/applications/${id}/withdraw`);
      await reload();
    } catch (e) {
      setProblem(messageOf(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <Screen edges={['bottom']} onRefresh={reload} refreshing={refreshing}>
      <Segments
        value={tab}
        onChange={setTab}
        options={[
          { value: 'open', label: 'Open jobs', count: data?.jobs.length },
          { value: 'mine', label: 'My applications', count: data?.applications.length },
        ]}
      />
      {error ? <Alert text={error} /> : null}
      {problem ? <Alert text={problem} /> : null}
      {loading ? <Loading /> : null}
      {data && tab === 'open' ? (
        data.jobs.length ? (
          <View style={{ gap: 10 }}>
            {data.jobs.map((j) => (
              <ListRow
                key={j.id}
                icon="work-outline"
                tone="iris"
                title={j.title}
                subtitle={[j.department, j.location, j.employment_type, j.closing_date ? `Closes ${shortDay(j.closing_date)}` : null].filter(Boolean).join(' · ')}
                badge={j.applied ? <Badge label="Applied" /> : j.internal_only ? <Badge label="Internal" /> : undefined}
                onPress={() => router.push(`/jobs/${j.id}`)}
              />
            ))}
          </View>
        ) : (
          <Empty icon="work-outline" title="No open jobs right now" text="New roles appear here as soon as HR publishes them." />
        )
      ) : null}
      {data && tab === 'mine' ? (
        data.applications.length ? (
          <View style={{ gap: 10 }}>
            {data.applications.map((m) => (
              <Card key={m.id} style={{ gap: 10 }}>
                <ListRow icon="description" tone="neutral" title={m.job_title} subtitle={`Applied ${shortDay(m.applied_at.slice(0, 10))}`} badge={<Badge tone={TONES[m.status] ?? 'neutral'} label={m.status_label} />} />
                {m.can_withdraw ? <Button label="Withdraw" variant="secondary" busy={busy === m.id} onPress={() => void withdraw(m.id)} /> : null}
              </Card>
            ))}
          </View>
        ) : (
          <Empty icon="description" title="No applications yet" text="Jobs you apply for show here with their status." />
        )
      ) : null}
    </Screen>
  );
}
