/** A conversation (design: app.chat_conversation): messages with mentions, attachments
 * and reactions, the pinned message, who has seen your last message, and the composer.
 * Hold a message to react, edit, pin or delete it. Kept live by the chat socket. */

import * as ImagePicker from 'expo-image-picker';
import * as Linking from 'expo-linking';
import { router, Stack, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  FlatList,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  Alert as SystemAlert,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { Alert, Icon, Loading, styles } from '../../components/ui';
import { taskPathFor } from '../../lib/agents';
import { messageOf } from '../../lib/api';
import { useChatNotices, type ChatMessage, type MessagePage, type Receipt } from '../../lib/chat';
import type { QueuedPhoto } from '../../lib/clockQueue';
import { openAttachment } from '../../lib/files';
import { clockTime, initials, shortDay } from '../../lib/format';
import { useSession } from '../../lib/session';
import { colors, radius, shadow, tones } from '../../lib/theme';

/** The server's reactions (chat/models.py REACTIONS). */
const REACTIONS = ['👍', '❤️', '😂', '🎉', '😮', '🙏'];

type Details = { title: string; kind: string; read_only: boolean; pins: { message_id: string; sender: string; body: string }[] };

const localDay = (iso: string) => {
  const d = new Date(iso);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

function merge(current: ChatMessage[], incoming: ChatMessage[]): ChatMessage[] {
  const byId = new Map(current.map((m) => [m.id, m]));
  for (const m of incoming) byId.set(m.id, m);
  return [...byId.values()].sort((a, b) => a.id.localeCompare(b.id));
}

export default function ConversationScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api, server, token } = useSession();
  const [details, setDetails] = useState<Details | null>(null);
  const [items, setItems] = useState<ChatMessage[] | null>(null);
  const [more, setMore] = useState(false);
  const [readOnly, setReadOnly] = useState(false);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [text, setText] = useState('');
  const [photo, setPhoto] = useState<QueuedPhoto | null>(null);
  const [editing, setEditing] = useState<ChatMessage | null>(null);
  const [chosen, setChosen] = useState<ChatMessage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const loadingOlder = useRef(false);

  const latest = useCallback(async () => {
    const page = await api<MessagePage>('GET', `/chat/${id}/messages`);
    setItems((cur) => merge(cur ?? [], page.messages));
    setReadOnly(page.read_only);
    setReceipt(page.receipt);
  }, [api, id]);

  const markRead = useCallback(() => api('POST', `/chat/${id}/read`).catch(() => undefined), [api, id]);

  const loadDetails = useCallback(
    () => api<Details>('GET', `/chat/${id}`).then(setDetails).catch((e) => setError(messageOf(e))),
    [api, id],
  );

  useFocusEffect(
    useCallback(() => {
      void (async () => {
        try {
          const page = await api<MessagePage>('GET', `/chat/${id}/messages`);
          setItems(page.messages);
          setMore(page.more_before);
          setReadOnly(page.read_only);
          setReceipt(page.receipt);
          setError(null);
          await markRead();
        } catch (e) {
          setError(messageOf(e));
        }
      })();
      void loadDetails();
    }, [api, id, markRead, loadDetails]),
  );

  useChatNotices((n) => {
    if (n.conversation !== id) return;
    if (n.type === 'message') {
      void latest().then(markRead);
    } else if (n.type === 'changed' || n.type === 'read') {
      void latest();
      if (n.type === 'changed') void loadDetails();
    }
  });

  const older = async () => {
    if (!more || !items?.length || loadingOlder.current) return;
    loadingOlder.current = true;
    try {
      const page = await api<MessagePage>('GET', `/chat/${id}/messages?before=${items[0].id}`);
      setItems((cur) => merge(cur ?? [], page.messages));
      setMore(page.more_before);
    } finally {
      loadingOlder.current = false;
    }
  };

  const send = async () => {
    if (sending) return;
    setSending(true);
    setError(null);
    try {
      if (editing) {
        const changed = await api<ChatMessage>('POST', `/chat/${id}/messages/${editing.id}/edit`, { json: { body: text } });
        setItems((cur) => merge(cur ?? [], [changed]));
        setEditing(null);
      } else {
        const form = new FormData();
        form.append('body', text);
        if (photo) form.append('file', photo as unknown as Blob);
        const sent = await api<ChatMessage>('POST', `/chat/${id}/messages`, { form });
        setItems((cur) => merge(cur ?? [], [sent]));
        setPhoto(null);
      }
      setText('');
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setSending(false);
    }
  };

  const act = async (message: ChatMessage, action: 'react' | 'pin' | 'delete', emoji = '') => {
    setChosen(null);
    try {
      const changed = await api<ChatMessage>('POST', `/chat/${id}/messages/${message.id}/${action}`, { json: { emoji } });
      setItems((cur) => merge(cur ?? [], [changed]));
      if (action === 'pin') void loadDetails();
    } catch (e) {
      setError(messageOf(e));
    }
  };

  const confirmDelete = (message: ChatMessage) => {
    setChosen(null);
    SystemAlert.alert('Delete this message?', 'It is removed for everyone, with its attachments.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Delete', style: 'destructive', onPress: () => void act(message, 'delete') },
    ]);
  };

  const attach = async (camera: boolean) => {
    const permission = camera ? await ImagePicker.requestCameraPermissionsAsync() : await ImagePicker.requestMediaLibraryPermissionsAsync();
    if (!permission.granted) return;
    const options: ImagePicker.ImagePickerOptions = { mediaTypes: ['images'], quality: 0.7 };
    const result = camera ? await ImagePicker.launchCameraAsync(options) : await ImagePicker.launchImageLibraryAsync(options);
    if (result.canceled) return;
    const a = result.assets[0];
    setPhoto({ uri: a.uri, name: a.fileName ?? 'photo.jpg', type: a.mimeType ?? 'image/jpeg' });
  };

  const open = async (url: string, name: string) => {
    if (!server || !token) return;
    try {
      await openAttachment(server, token, url, name);
    } catch {
      setError("That file couldn't be opened. Try again when you have signal.");
    }
  };

  const newestFirst = [...(items ?? [])].reverse();
  const lastMine = newestFirst.find((m) => !m.deleted)?.mine ? newestFirst.find((m) => !m.deleted)?.id : null;
  const pin = details?.pins[0];

  return (
    <SafeAreaView style={styles.screen} edges={['bottom']}>
      <Stack.Screen
        options={{
          title: details?.title ?? 'Chat',
          headerRight: () => (
            <Pressable accessibilityRole="button" accessibilityLabel="Chat details" onPress={() => router.push(`/chat/details/${id}`)} style={{ padding: 8 }}>
              <Icon name="info-outline" size={22} color={colors.ink2} />
            </Pressable>
          ),
        }}
      />
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined} keyboardVerticalOffset={90}>
        {pin ? (
          <Pressable accessibilityRole="button" onPress={() => router.push(`/chat/details/${id}`)} style={s.pinned}>
            <Icon name="push-pin" size={16} color={colors.iris} />
            <Text style={[styles.bodySm, { flex: 1, color: colors.ink }]} numberOfLines={1}>
              <Text style={{ color: colors.iris, fontWeight: '600' }}>Pinned: </Text>
              {pin.body || 'An attachment'}
            </Text>
            <Text style={[styles.label, { color: colors.iris, fontSize: 12 }]}>View</Text>
          </Pressable>
        ) : null}
        {error ? (
          <View style={{ padding: 12 }}>
            <Alert text={error} />
          </View>
        ) : null}
        {items === null ? (
          <Loading />
        ) : (
          <FlatList
            data={newestFirst}
            inverted
            keyExtractor={(m) => m.id}
            contentContainerStyle={{ padding: 14, gap: 10 }}
            onEndReached={() => void older()}
            onEndReachedThreshold={0.3}
            renderItem={({ item, index }) => {
              const olderOne = newestFirst[index + 1];
              const newDay = !olderOne || localDay(olderOne.created_at) !== localDay(item.created_at);
              const startsGroup =
                newDay || !olderOne || olderOne.sender_id !== item.sender_id || new Date(item.created_at).getTime() - new Date(olderOne.created_at).getTime() > 10 * 60_000;
              return (
                <View style={{ gap: 10 }}>
                  {newDay ? (
                    <View style={s.day}>
                      <Text style={[styles.overline, { fontSize: 11 }]}>{shortDay(localDay(item.created_at)).toUpperCase()}</Text>
                    </View>
                  ) : null}
                  <Bubble
                    message={item}
                    showName={startsGroup}
                    onHold={() => (item.deleted ? undefined : setChosen(item))}
                    onReact={(emoji) => void act(item, 'react', emoji)}
                    onOpen={(url, name) => void open(url, name)}
                  />
                  {item.id === lastMine && receipt?.mine && receipt.count ? (
                    <Text style={[styles.muted, { alignSelf: 'flex-end', fontSize: 11 }]}>
                      {receipt.show_names ? `Seen by ${receipt.names.join(', ')}` : `Seen by ${receipt.count} of ${receipt.of}`}
                    </Text>
                  ) : null}
                </View>
              );
            }}
          />
        )}

        {readOnly ? (
          <View style={s.readOnly}>
            <Icon name="lock-outline" size={18} color={colors.ink3} />
            <Text style={styles.muted}>This channel is read-only: its department has closed.</Text>
          </View>
        ) : (
          <View style={s.composer}>
            {editing ? (
              <View style={s.editing}>
                <Icon name="edit" size={16} color={colors.iris} />
                <Text style={[styles.bodySm, { flex: 1 }]}>Editing your message</Text>
                <Pressable accessibilityRole="button" onPress={() => { setEditing(null); setText(''); }}>
                  <Text style={[styles.label, { color: colors.iris }]}>Cancel</Text>
                </Pressable>
              </View>
            ) : null}
            {photo ? (
              <View style={s.editing}>
                <Icon name="image" size={16} color={colors.iris} />
                <Text style={[styles.bodySm, { flex: 1 }]} numberOfLines={1}>{photo.name}</Text>
                <Pressable accessibilityRole="button" onPress={() => setPhoto(null)}>
                  <Text style={[styles.label, { color: colors.iris }]}>Remove</Text>
                </Pressable>
              </View>
            ) : null}
            <View style={s.inputRow}>
              {!editing ? (
                <>
                  <Pressable accessibilityRole="button" accessibilityLabel="Take a photo" onPress={() => void attach(true)} style={s.round}>
                    <Icon name="photo-camera" size={22} color={colors.ink2} />
                  </Pressable>
                  <Pressable accessibilityRole="button" accessibilityLabel="Attach a photo" onPress={() => void attach(false)} style={s.round}>
                    <Icon name="attach-file" size={22} color={colors.ink2} />
                  </Pressable>
                </>
              ) : null}
              <TextInput
                value={text}
                onChangeText={setText}
                placeholder={`Message ${details?.title ?? ''}`.trim()}
                placeholderTextColor={colors.ink3}
                multiline
                maxLength={4000}
                style={s.input}
                accessibilityLabel="Message"
              />
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={editing ? 'Save' : 'Send'}
                onPress={() => void send()}
                disabled={sending || (!text.trim() && !photo)}
                style={[s.send, sending || (!text.trim() && !photo) ? { opacity: 0.5 } : null]}
              >
                <Icon name={editing ? 'check' : 'send'} size={19} color={colors.onIris} />
              </Pressable>
            </View>
          </View>
        )}
      </KeyboardAvoidingView>

      <Modal visible={!!chosen} transparent animationType="fade" onRequestClose={() => setChosen(null)}>
        <Pressable style={s.backdrop} onPress={() => setChosen(null)}>
          <View style={s.sheet}>
            <View style={s.emojiRow}>
              {REACTIONS.map((emoji) => (
                <Pressable key={emoji} accessibilityRole="button" accessibilityLabel={`React ${emoji}`} onPress={() => chosen && void act(chosen, 'react', emoji)} style={s.emoji}>
                  <Text style={{ fontSize: 26 }}>{emoji}</Text>
                </Pressable>
              ))}
            </View>
            {chosen?.can_edit ? (
              <SheetRow icon="edit" label="Edit" onPress={() => { setEditing(chosen); setText(chosen.body); setChosen(null); }} />
            ) : null}
            <SheetRow icon="push-pin" label={chosen?.pinned_by !== null && chosen?.pinned_by !== undefined ? 'Unpin' : 'Pin'} onPress={() => chosen && void act(chosen, 'pin')} />
            {chosen?.can_delete ? <SheetRow icon="delete-outline" label="Delete" danger onPress={() => chosen && confirmDelete(chosen)} /> : null}
          </View>
        </Pressable>
      </Modal>
    </SafeAreaView>
  );
}

/** An agent's card (18d): its title and text, and links; a task opens in the app (18g),
 * anything else on the web. */
function AgentCard({ card }: { card: NonNullable<ChatMessage['card']> }) {
  const { server } = useSession();
  const tone = tones[card.tone ?? 'neutral'] ?? tones.neutral; // an unknown tone looks neutral
  const open = (url: string) => {
    const inApp = taskPathFor(url);
    if (inApp) router.push(inApp);
    else if (server) void Linking.openURL(url.startsWith('http') ? url : `${server}${url}`);
  };
  return (
    <View style={[s.card, { borderLeftColor: tone.fg }]}>
      {card.title ? <Text style={[styles.label, { fontWeight: '700', color: colors.ink }]}>{card.title}</Text> : null}
      {card.text ? <Text style={[styles.bodySm, { color: colors.ink2 }]}>{card.text}</Text> : null}
      {card.links?.length ? (
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6 }}>
          {card.links.filter((l) => l?.href).map((l) => (
            <Pressable key={l.href + l.label} accessibilityRole="link" onPress={() => open(l.href)} style={s.cardLink}>
              <Text style={[styles.label, { fontSize: 13 }]}>{l.label}</Text>
              <Icon name={taskPathFor(l.href) ? 'arrow-forward' : 'open-in-new'} size={14} color={colors.ink2} />
            </Pressable>
          ))}
        </View>
      ) : null}
    </View>
  );
}

function Bubble({
  message: m,
  showName,
  onHold,
  onReact,
  onOpen,
}: {
  message: ChatMessage;
  showName: boolean;
  onHold: () => void;
  onReact: (emoji: string) => void;
  onOpen: (url: string, name: string) => void;
}) {
  const time = clockTime(m.created_at);
  return (
    <View style={[{ maxWidth: '86%', gap: 4 }, m.mine ? { alignSelf: 'flex-end', alignItems: 'flex-end' } : { alignSelf: 'flex-start' }]}>
      {!m.mine && showName ? (
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6, marginLeft: 2 }}>
          <View style={s.mini}>
            <Text style={{ fontSize: 10, fontWeight: '700', color: colors.ink2 }}>{initials(m.sender)}</Text>
          </View>
          <Text style={[styles.label, { fontSize: 12, fontWeight: '600' }]}>{m.sender}</Text>
          <Text style={[styles.muted, { fontSize: 11 }]}>{time}</Text>
        </View>
      ) : null}
      <Pressable onLongPress={onHold} delayLongPress={300} accessibilityHint="Hold for reactions and more">
        {m.deleted ? (
          <View style={[s.bubble, s.deleted]}>
            <Icon name="delete-outline" size={16} color={colors.ink3} />
            <Text style={[styles.muted, { fontStyle: 'italic' }]}>Message deleted</Text>
          </View>
        ) : (
          <View style={[s.bubble, m.mine ? s.mine : s.theirs, m.mentions_me ? s.mentioned : null]}>
            {m.segments.length ? (
              <Text style={[styles.body, { fontSize: 15, lineHeight: 22, color: m.mine ? colors.onIris : colors.ink }]}>
                {m.segments.map((seg, i) =>
                  seg.mention ? (
                    <Text key={i} style={[s.mention, seg.me ? { backgroundColor: colors.limeContainer, color: colors.ink } : null, m.mine ? { backgroundColor: 'rgba(255,255,255,0.22)', color: colors.onIris } : null]}>
                      {seg.text}
                    </Text>
                  ) : (
                    <Text key={i}>{seg.text}</Text>
                  ),
                )}
              </Text>
            ) : null}
            {m.attachments.map((a) => (
              <Pressable key={a.url} accessibilityRole="button" onPress={() => onOpen(a.url, a.name)} style={[s.file, m.mine ? { backgroundColor: 'rgba(255,255,255,0.15)' } : null]}>
                <Icon name="description" size={20} color={m.mine ? colors.onIris : colors.iris} />
                <View style={{ flex: 1 }}>
                  <Text style={[styles.label, { color: m.mine ? colors.onIris : colors.ink }]} numberOfLines={1}>
                    {a.name}
                  </Text>
                  <Text style={{ fontSize: 11, color: m.mine ? colors.onIris : colors.ink3 }}>{Math.max(1, Math.round(a.size_bytes / 1024))} KB</Text>
                </View>
                <Icon name="download" size={18} color={m.mine ? colors.onIris : colors.ink2} />
              </Pressable>
            ))}
          </View>
        )}
        {m.card && !m.deleted ? <AgentCard card={m.card} /> : null}
      </Pressable>
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 4, alignItems: 'center' }}>
        {m.reactions.map((r) => (
          <Pressable
            key={r.emoji}
            accessibilityRole="button"
            accessibilityLabel={`${r.emoji} ${r.count}: ${r.names.join(', ')}`}
            onPress={() => onReact(r.emoji)}
            style={[s.reaction, r.mine ? { borderColor: colors.iris, backgroundColor: colors.irisTint } : null]}
          >
            <Text style={{ fontSize: 12 }}>{r.emoji}</Text>
            <Text style={[styles.label, { fontSize: 11 }]}>{r.count}</Text>
          </Pressable>
        ))}
        {m.mine || !showName ? (
          <Text style={[styles.muted, { fontSize: 11 }]}>
            {m.mine ? time : ''}
            {m.edited ? (m.mine ? ' · edited' : 'edited') : ''}
            {m.pinned_by !== null ? ' · pinned' : ''}
          </Text>
        ) : m.edited || m.pinned_by !== null ? (
          <Text style={[styles.muted, { fontSize: 11 }]}>
            {[m.edited ? 'edited' : null, m.pinned_by !== null ? 'pinned' : null].filter(Boolean).join(' · ')}
          </Text>
        ) : null}
      </View>
    </View>
  );
}

function SheetRow({ icon, label, onPress, danger }: { icon: 'edit' | 'push-pin' | 'delete-outline'; label: string; onPress: () => void; danger?: boolean }) {
  return (
    <Pressable accessibilityRole="button" onPress={onPress} style={s.sheetRow}>
      <Icon name={icon} size={22} color={danger ? colors.dangerText : colors.ink2} />
      <Text style={[styles.label, { color: danger ? colors.dangerText : colors.ink, fontWeight: '600' }]}>{label}</Text>
    </Pressable>
  );
}

const s = StyleSheet.create({
  pinned: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: 14, paddingVertical: 8, backgroundColor: colors.irisTint },
  day: { alignSelf: 'center', paddingHorizontal: 12, paddingVertical: 4, borderRadius: radius.pill, backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.line },
  bubble: { paddingHorizontal: 13, paddingVertical: 10, borderRadius: 18, gap: 8 },
  mine: { backgroundColor: colors.iris, borderTopRightRadius: 6 },
  theirs: { backgroundColor: colors.surface, borderTopLeftRadius: 6, borderWidth: 1, borderColor: colors.line },
  mentioned: { borderColor: colors.limeInk },
  deleted: { flexDirection: 'row', alignItems: 'center', gap: 6, borderWidth: 1, borderStyle: 'dashed', borderColor: colors.line, backgroundColor: colors.muted },
  mention: { fontWeight: '600', color: colors.iris, backgroundColor: colors.irisTint },
  mini: { width: 22, height: 22, borderRadius: 11, backgroundColor: colors.sunken, alignItems: 'center', justifyContent: 'center' },
  file: { flexDirection: 'row', alignItems: 'center', gap: 10, padding: 10, borderRadius: 12, backgroundColor: colors.sunken, minWidth: 220 },
  reaction: { flexDirection: 'row', alignItems: 'center', gap: 3, paddingHorizontal: 8, paddingVertical: 2, borderRadius: radius.pill, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface },
  composer: { borderTopWidth: 1, borderTopColor: colors.line, backgroundColor: colors.surface, padding: 10, gap: 8 },
  editing: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: 6 },
  inputRow: { flexDirection: 'row', alignItems: 'flex-end', gap: 6 },
  round: { width: 40, height: 40, borderRadius: 20, alignItems: 'center', justifyContent: 'center' },
  input: { flex: 1, minHeight: 40, maxHeight: 120, paddingHorizontal: 14, paddingTop: 10, paddingBottom: 10, borderRadius: 20, backgroundColor: colors.sunken, fontSize: 15, color: colors.ink },
  send: { width: 40, height: 40, borderRadius: 20, backgroundColor: colors.iris, alignItems: 'center', justifyContent: 'center' },
  readOnly: { flexDirection: 'row', alignItems: 'center', gap: 8, padding: 14, borderTopWidth: 1, borderTopColor: colors.line, backgroundColor: colors.surface },
  card: { marginTop: 4, padding: 12, gap: 6, borderRadius: radius.md, borderLeftWidth: 3, backgroundColor: colors.surface, maxWidth: 320, ...shadow },
  cardLink: { flexDirection: 'row', alignItems: 'center', gap: 4, paddingHorizontal: 10, minHeight: 32, borderRadius: radius.md, borderWidth: 1, borderColor: colors.line },
  backdrop: { flex: 1, backgroundColor: 'rgba(22,22,42,0.35)', justifyContent: 'flex-end' },
  sheet: { backgroundColor: colors.surface, borderTopLeftRadius: 20, borderTopRightRadius: 20, padding: 16, paddingBottom: 32, gap: 4 },
  emojiRow: { flexDirection: 'row', justifyContent: 'space-between', paddingBottom: 8 },
  emoji: { width: 48, height: 48, borderRadius: 24, alignItems: 'center', justifyContent: 'center', backgroundColor: colors.sunken },
  sheetRow: { flexDirection: 'row', alignItems: 'center', gap: 14, minHeight: 48 },
});
