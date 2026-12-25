/** Who a customer chat is with (design: app.customer_details): the ERP customer, their
 * orders, their invoices for people who may see them, and what the bot remembers. Someone
 * who may reply links the right customer, or adds a new one. */

import { Stack, useLocalSearchParams } from 'expo-router';
import { useEffect, useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';

import { ChannelBadge } from '../../../components/channels';
import { Sheet, SheetRow } from '../../../components/Sheet';
import { Alert, Badge, Button, Card, Field, Icon, Loading, Screen, styles } from '../../../components/ui';
import { ApiError, messageOf } from '../../../lib/api';
import type { Choice, CustomerPanel, Line } from '../../../lib/conversations';
import { fullDate } from '../../../lib/format';
import { money } from '../../../lib/money';
import { useSession } from '../../../lib/session';
import { colors, tones, type Tone } from '../../../lib/theme';
import { useApi } from '../../../lib/useApi';

export default function CustomerDetails() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api } = useSession();
  const base = `/conversations/${id}/customer`;
  const { data: panel, error, loading, refreshing, reload, setData } = useApi<CustomerPanel>(base);
  const [menu, setMenu] = useState(false);
  const [changing, setChanging] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [fields, setFields] = useState<Record<string, string>>({});

  /** Link, remove the link, or add: the answer is the panel as it is now. */
  const act = async (what: string, path: string, json: unknown = {}) => {
    if (busy) return;
    setBusy(what);
    setProblem(null);
    setFields({});
    try {
      setData(await api<CustomerPanel>('POST', `${base}/${path}`, { json }));
      setChanging(false);
    } catch (e) {
      const given = e instanceof ApiError ? e.fields : {};
      if (path === 'add' && Object.keys(given).length) setFields(given);
      else setProblem(Object.values(given)[0] ?? messageOf(e));
    } finally {
      setBusy(null);
    }
  };

  if (loading) return <Loading />;
  if (!panel) {
    return (
      <Screen edges={['bottom']} onRefresh={() => void reload()} refreshing={refreshing}>
        <Alert text={error ?? 'Something went wrong. Please try again.'} />
      </Screen>
    );
  }
  const linked = panel.linked;
  const finding = panel.may_link && (!linked || changing);
  return (
    <>
      <Stack.Screen
        options={{
          headerRight: () =>
            linked && panel.may_link ? (
              <Pressable accessibilityRole="button" accessibilityLabel="Customer options" onPress={() => setMenu(true)} style={s.menu}>
                <Icon name="more-vert" size={24} color={colors.ink2} />
              </Pressable>
            ) : null,
        }}
      />
      <Screen edges={['bottom']} onRefresh={() => void reload()} refreshing={refreshing}>
        {error ? <Alert tone="warning" text={error} /> : null}
        <Card style={{ padding: 16, gap: 14 }}>
          <View style={{ flexDirection: 'row', alignItems: 'center', gap: 14 }}>
            <View style={s.avatar}>
              <Text style={[styles.h3, { color: colors.onIris }]}>{panel.initials}</Text>
            </View>
            <View style={{ flex: 1, minWidth: 0 }}>
              <Text style={styles.h2} numberOfLines={2}>
                {panel.name}
              </Text>
              {panel.phone ? <Text style={styles.bodySm}>{panel.phone}</Text> : null}
              {panel.email ? (
                <Text style={styles.bodySm} numberOfLines={1}>
                  {panel.email}
                </Text>
              ) : null}
              {linked ? (
                <Text style={[styles.muted, { fontSize: 12, marginTop: 2 }]}>
                  {[linked.name.toLowerCase() !== panel.name.toLowerCase() ? linked.name : null, linked.code, linked.how].filter(Boolean).join(' · ')}
                </Text>
              ) : null}
            </View>
          </View>
          <View style={s.facts}>
            <Fact label="Channel">
              <ChannelBadge channel={panel.channel} label={panel.channel_label} />
            </Fact>
            <Fact label="First contact" value={fullDate(panel.first_contact)} />
            <Fact label="Last branch" value={panel.last_branch ?? '—'} />
          </View>
        </Card>

        {problem ? <Alert text={problem} /> : null}

        {finding ? (
          <Finder panel={panel} base={base} busy={busy} fields={fields} changing={!!linked} onCancel={() => setChanging(false)} act={act} />
        ) : linked ? (
          <>
            <Lines title="Orders" rows={panel.orders} none="No orders yet." />
            {panel.invoices ? <Lines title="Invoices" rows={panel.invoices} none="No invoices yet." owes={Number(panel.owes) > 0 ? money(panel.owes) : undefined} /> : null}
          </>
        ) : (
          <Text style={styles.muted}>Not linked to a customer yet.</Text>
        )}

        {panel.memory && !changing ? (
          <Card style={{ padding: 16, gap: 10 }}>
            <Text style={styles.h3}>What the bot remembers</Text>
            {panel.memory.facts.map((fact) => (
              <View key={fact} style={{ flexDirection: 'row', gap: 10 }}>
                <View style={s.dot} />
                <Text style={[styles.bodySm, { flex: 1, color: colors.ink }]}>{fact}</Text>
              </View>
            ))}
            {panel.memory.chats.map((past) => (
              <Text key={past} style={styles.muted}>
                {past}
              </Text>
            ))}
          </Card>
        ) : null}
      </Screen>

      <Sheet open={menu} onClose={() => setMenu(false)}>
        <SheetRow
          icon="search"
          label="Change customer"
          onPress={() => {
            setMenu(false);
            setProblem(null);
            setFields({});
            setChanging(true);
          }}
        />
        <SheetRow
          icon="link-off"
          danger
          label="Remove link"
          onPress={() => {
            setMenu(false);
            void act('unlink', 'unlink');
          }}
        />
      </Sheet>
    </>
  );
}

function Fact({ label, value, children }: { label: string; value?: string; children?: React.ReactNode }) {
  return (
    <View style={s.fact}>
      <Text style={styles.bodySm}>{label}</Text>
      {children ?? (
        <Text style={[styles.label, { flexShrink: 1, textAlign: 'right' }]} numberOfLines={2}>
          {value}
        </Text>
      )}
    </View>
  );
}

function Lines({ title, rows, none, owes }: { title: string; rows: Line[]; none: string; owes?: string }) {
  return (
    <Card style={{ padding: 16, gap: 4 }}>
      <View style={[s.fact, { minHeight: 28 }]}>
        <Text style={styles.h3}>{title}</Text>
        {owes ? <Text style={[styles.label, { color: colors.warningText, fontWeight: '600' }]}>Owes {owes}</Text> : null}
      </View>
      {rows.map((r, i) => (
        <View key={r.number} style={[s.line, i ? { borderTopWidth: 1, borderTopColor: colors.line } : null]}>
          <View style={s.fact}>
            <Text style={[styles.label, { flexShrink: 1 }]} numberOfLines={1}>
              {r.number}
            </Text>
            <Text style={[styles.label, { fontWeight: '600' }]}>{money(r.total)}</Text>
          </View>
          <View style={s.fact}>
            <Text style={[styles.muted, { flexShrink: 1 }]}>{r.detail}</Text>
            <Badge tone={(r.tone in tones ? r.tone : 'neutral') as Tone} label={r.status} />
          </View>
        </View>
      ))}
      {!rows.length ? <Text style={styles.muted}>{none}</Text> : null}
    </Card>
  );
}

function Finder({
  panel,
  base,
  busy,
  fields,
  changing,
  onCancel,
  act,
}: {
  panel: CustomerPanel;
  base: string;
  busy: string | null;
  fields: Record<string, string>;
  changing: boolean;
  onCancel: () => void;
  act: (what: string, path: string, json?: unknown) => Promise<void>;
}) {
  const { api } = useSession();
  const [q, setQ] = useState('');
  const [found, setFound] = useState<{ q: string; rows: Choice[] } | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [name, setName] = useState(panel.name);
  const [phone, setPhone] = useState('');
  const [email, setEmail] = useState('');
  const needle = q.trim();

  useEffect(() => {
    if (needle.length < 2) return;
    let dropped = false;
    const timer = setTimeout(() => {
      api<{ customers: Choice[] }>('GET', `${base}/search?q=${encodeURIComponent(needle)}`)
        .then((r) => {
          if (dropped) return;
          setFound({ q: needle, rows: r.customers });
          setFailed(null);
        })
        .catch((e) => {
          if (!dropped) setFailed(messageOf(e));
        });
    }, 300);
    return () => {
      dropped = true;
      clearTimeout(timer);
    };
  }, [api, base, needle]);

  const own = [panel.phone ? 'phone' : null, panel.email ? 'email' : null].filter(Boolean).join(' and ');
  const link = (c: Choice) => void act(c.id, 'link', { customer_id: c.id });
  const looking = needle.length > 1;
  return (
    <>
      {changing ? <Button variant="secondary" icon="arrow-back" label="Keep the customer it has" onPress={onCancel} /> : null}
      {!changing && panel.suggestions.length ? (
        <Card style={{ padding: 16, gap: 8 }}>
          <View style={s.ask}>
            <Text style={styles.h3}>Is this the same person?</Text>
            {panel.caution ? <Text style={styles.bodySm}>{panel.caution}</Text> : null}
          </View>
          <Choices rows={panel.suggestions} busy={busy} onLink={link} />
        </Card>
      ) : null}
      <Card style={{ padding: 16, gap: 12 }}>
        <Text style={styles.h3}>{panel.suggestions.length || changing ? 'Find another customer' : 'Find the customer'}</Text>
        <View style={s.search}>
          <Icon name="search" size={20} color={colors.ink3} />
          <TextInput value={q} onChangeText={setQ} placeholder="Name, phone or email" placeholderTextColor={colors.ink3} style={[styles.body, { flex: 1 }]} accessibilityLabel="Search customers by name, phone or email" autoCorrect={false} autoCapitalize="none" maxLength={80} />
        </View>
        {looking && failed ? <Text style={styles.error}>{failed}</Text> : null}
        {looking && !failed && found?.q !== needle ? <ActivityIndicator color={colors.iris} /> : null}
        {looking && found?.q === needle ? found.rows.length ? <Choices rows={found.rows} busy={busy} onLink={link} /> : <Text style={styles.muted}>No customer matches.</Text> : null}
      </Card>
      <Card style={{ padding: 16, gap: 14 }}>
        <Text style={styles.h3}>Add as a new customer</Text>
        <Field label="Name" value={name} onChangeText={setName} maxLength={200} error={fields.customer_name} autoCapitalize="words" />
        <Field label="Phone" value={phone} onChangeText={setPhone} maxLength={60} placeholder={panel.phone ?? undefined} keyboardType="phone-pad" error={fields.customer_phone} />
        <Field label="Email" value={email} onChangeText={setEmail} maxLength={254} placeholder={panel.email ?? undefined} keyboardType="email-address" autoCapitalize="none" autoCorrect={false} error={fields.customer_email} />
        <Text style={styles.muted}>{own ? `Leave these empty to use the chat’s own ${own}.` : 'Enter a phone number or an email.'}</Text>
        <Button label="Add and link" onPress={() => void act('add', 'add', { name, phone, email })} busy={busy === 'add'} disabled={!!busy} />
      </Card>
    </>
  );
}

function Choices({ rows, busy, onLink }: { rows: Choice[]; busy: string | null; onLink: (choice: Choice) => void }) {
  return (
    <View>
      {rows.map((c, i) => (
        <View key={c.id} style={[s.choice, i ? { borderTopWidth: 1, borderTopColor: colors.line } : null]}>
          <View style={{ flex: 1, minWidth: 0 }}>
            <Text style={[styles.label, { fontWeight: '600' }]}>{c.name}</Text>
            <Text style={styles.muted}>{[c.code, c.why].filter(Boolean).join(' · ')}</Text>
          </View>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={`Link ${c.name}, ${c.code}`}
            accessibilityState={{ busy: busy === c.id, disabled: !!busy }}
            disabled={!!busy}
            onPress={() => onLink(c)}
            style={[s.link, busy ? { opacity: 0.55 } : null]}
          >
            {busy === c.id ? <ActivityIndicator color={colors.ink} /> : <Text style={[styles.label, { fontWeight: '600' }]}>Link</Text>}
          </Pressable>
        </View>
      ))}
    </View>
  );
}

const s = StyleSheet.create({
  menu: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
  avatar: { width: 48, height: 48, borderRadius: 24, backgroundColor: colors.iris, alignItems: 'center', justifyContent: 'center' },
  facts: { gap: 12, paddingTop: 14, borderTopWidth: 1, borderTopColor: colors.line },
  fact: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12 },
  line: { gap: 4, paddingVertical: 11 },
  dot: { width: 6, height: 6, borderRadius: 3, marginTop: 7, backgroundColor: colors.ink },
  ask: { gap: 2, padding: 14, borderRadius: 12, backgroundColor: colors.sunken },
  search: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 44, paddingHorizontal: 14, borderRadius: 10, backgroundColor: colors.sunken },
  choice: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 10 },
  link: { minWidth: 64, height: 44, paddingHorizontal: 14, borderRadius: 10, borderWidth: 1, borderColor: colors.lineStrong, alignItems: 'center', justifyContent: 'center' },
});
