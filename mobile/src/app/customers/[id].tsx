/** A customer's chat (design: app.customer_chat): what they wrote, replying under your own
 * Chatwoot name or adding a private note, photos and files, who has the chat, and
 * resolving it. The ERP is asked for changes every few seconds while the chat is open. */

import * as DocumentPicker from 'expo-document-picker';
import * as ImagePicker from 'expo-image-picker';
import { router, Stack, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback, useRef, useState } from 'react';
import {
  ActivityIndicator,
  FlatList,
  Image,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  useWindowDimensions,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { afterClosing, Sheet, SheetRow } from '../../components/Sheet';
import { Alert, Badge, Button, Field, Icon, Loading, styles } from '../../components/ui';
import { ApiError, messageOf, OfflineError } from '../../lib/api';
import {
  FILE_TYPES,
  MAX_FILE_BYTES,
  newestFirst,
  photoName,
  POLL_MS,
  SEND_TIMEOUT_MS,
  sendProblem,
  type Bubble,
  type ChatFile,
  type ChatPoll,
  type OpenChat,
} from '../../lib/conversations';
import { openAttachment } from '../../lib/files';
import { useSession } from '../../lib/session';
import { colors, radius } from '../../lib/theme';

type Picked = { uri: string; name: string; type: string };
type Mode = 'reply' | 'note';

/** The field's own message ("WhatsApp takes photos up to 5 MB…") before the general one. */
function why(error: unknown): string {
  if (error instanceof ApiError) return Object.values(error.fields)[0] ?? error.message;
  return messageOf(error);
}

export default function CustomerChatScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { api, server, token, me } = useSession();
  const { width } = useWindowDimensions();
  const [chat, setChat] = useState<OpenChat | null>(null);
  const [lost, setLost] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [warning, setWarning] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>('reply');
  const [text, setText] = useState('');
  const [file, setFile] = useState<Picked | null>(null);
  const [sending, setSending] = useState(false);
  const [working, setWorking] = useState(false);
  const [sheet, setSheet] = useState<'menu' | 'people' | 'attach' | null>(null);
  const [find, setFind] = useState('');
  const [photo, setPhoto] = useState<ChatFile | null>(null);
  const version = useRef('');
  /** Counts what this person did, so an answer asked for before it can't undo it on screen. */
  const step = useRef(0);
  const asking = useRef(false);

  const show = useCallback((next: OpenChat) => {
    step.current += 1;
    version.current = next.version;
    setChat(next);
  }, []);

  const refresh = useCallback(
    async (everything = false) => {
      if (asking.current && !everything) return;
      asking.current = true;
      const before = step.current;
      try {
        const now = await api<ChatPoll>('GET', `/conversations/${id}?seen=${everything ? '' : encodeURIComponent(version.current)}`);
        if (before !== step.current) return;
        if (now.changed) {
          version.current = now.version;
          setChat(now);
        }
        setLost(null);
      } catch (e) {
        // Moved to a branch this person can't see, or no signal: say so, keep what's here.
        if (e instanceof ApiError && e.status === 404) setChat(null);
        setLost(e instanceof ApiError && e.status === 404 ? "This chat isn't open to you any more." : messageOf(e));
      } finally {
        asking.current = false;
      }
    },
    [api, id],
  );

  useFocusEffect(
    useCallback(() => {
      void refresh(true);
      const timer = setInterval(() => void refresh(), POLL_MS);
      return () => clearInterval(timer);
    }, [refresh]),
  );

  /** Assign, resolve, reopen: the answer is the chat as it is now. */
  const act = async (path: string, json: unknown) => {
    if (working) return;
    setWorking(true);
    setError(null);
    setWarning(null);
    try {
      show(await api<OpenChat>('POST', `/conversations/${id}/${path}`, { json }));
    } catch (e) {
      setError(why(e));
      void refresh(true);
    } finally {
      setWorking(false);
    }
  };

  const send = async () => {
    const body = text;
    if (sending || (!body.trim() && !file)) return;
    setSending(true);
    setError(null);
    setWarning(null);
    const form = new FormData();
    form.append('content', body);
    form.append('mode', mode);
    if (file) form.append('file', file as unknown as Blob);
    try {
      const next = await api<OpenChat>('POST', `/conversations/${id}/reply`, { form }, SEND_TIMEOUT_MS);
      show(next);
      setWarning(next.warning);
      setText((now) => (now.startsWith(body) ? now.slice(body.length) : now));
      setFile(null);
    } catch (e) {
      setError(sendProblem(e) ?? `Not sent. ${why(e)}${body.trim() ? ' Your message is kept here.' : ''}`);
      void refresh(true);
    } finally {
      setSending(false);
    }
  };

  const takePhoto = async (camera: boolean) => {
    setError(null);
    try {
      if (camera && !(await ImagePicker.requestCameraPermissionsAsync()).granted) {
        setError('Allow the camera to take a photo.');
        return;
      }
      const options: ImagePicker.ImagePickerOptions = { mediaTypes: ['images'], quality: 0.7 };
      const result = camera ? await ImagePicker.launchCameraAsync(options) : await ImagePicker.launchImageLibraryAsync(options);
      if (result.canceled) return;
      const a = result.assets[0];
      const type = a.mimeType && FILE_TYPES.includes(a.mimeType) ? a.mimeType : 'image/jpeg';
      setFile({ uri: a.uri, name: photoName(a.fileName, type), type });
    } catch {
      setError("That photo couldn't be opened. Choose another.");
    }
  };

  const chooseFile = async () => {
    setError(null);
    try {
      const result = await DocumentPicker.getDocumentAsync({ type: FILE_TYPES });
      if (result.canceled) return;
      const a = result.assets[0];
      if (a.size && a.size > MAX_FILE_BYTES) {
        setError('Choose a file up to 15 MB.');
        return;
      }
      setFile({ uri: a.uri, name: a.name, type: a.mimeType ?? 'application/octet-stream' });
    } catch {
      setError("That file couldn't be opened. Choose another.");
    }
  };

  const open = async (f: ChatFile) => {
    if (!server || !token) return;
    try {
      await openAttachment(server, token, f.url, f.name);
    } catch {
      setError("That file couldn't be opened. Try again when you have signal.");
    }
  };

  const reply = chat?.reply;
  const acts = !!reply?.may_reply && reply.has_token;
  const mine = !!reply?.assignee_id && reply.assignee_id === me?.id;
  const needle = find.trim().toLowerCase();
  const people = [...(reply?.people ?? [])].sort((a, b) => Number(b.me) - Number(a.me)).filter((p) => !needle || p.name.toLowerCase().includes(needle));

  return (
    <SafeAreaView style={styles.screen} edges={['bottom']}>
      <Stack.Screen
        options={{
          title: chat?.name ?? 'Customer chat',
          headerTitleAlign: 'left',
          headerTitle: () => (
            <View style={{ width: Math.max(140, width - 180) }}>
              <Text style={[styles.h3, { lineHeight: 21 }]} numberOfLines={1}>
                {chat?.name ?? 'Customer chat'}
              </Text>
              {chat ? (
                <Text style={[styles.muted, { fontSize: 12, lineHeight: 16 }]} numberOfLines={1}>
                  {[chat.channel_label, chat.branch].filter(Boolean).join(' · ')}
                </Text>
              ) : null}
            </View>
          ),
          headerRight: () =>
            chat ? (
              <View style={{ flexDirection: 'row' }}>
                <Pressable accessibilityRole="button" accessibilityLabel="Customer details" onPress={() => router.push(`/customers/details/${id}`)} style={s.headerButton}>
                  <Icon name="person-outline" size={24} color={colors.ink2} />
                </Pressable>
                {acts ? (
                  <Pressable accessibilityRole="button" accessibilityLabel="More for this chat" onPress={() => setSheet('menu')} style={s.headerButton}>
                    <Icon name="more-vert" size={24} color={colors.ink2} />
                  </Pressable>
                ) : null}
              </View>
            ) : null,
        }}
      />
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined} keyboardVerticalOffset={90}>
        {chat ? (
          <View style={s.bar}>
            {acts ? (
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={`Assigned to ${mine ? 'you' : (chat.assignee ?? 'nobody')}. Change`}
                onPress={() => {
                  setFind('');
                  setSheet('people');
                }}
                style={s.assigned}
              >
                <Text style={[styles.label, { flexShrink: 1 }]} numberOfLines={1}>
                  {chat.assignee ? `Assigned to: ${mine ? 'You' : chat.assignee}` : 'Unassigned'}
                </Text>
                <Icon name="keyboard-arrow-down" size={20} color={colors.ink3} />
              </Pressable>
            ) : (
              <Text style={[styles.muted, { flexShrink: 1, paddingVertical: 12 }]} numberOfLines={1}>
                {chat.assignee ? `Assigned to: ${mine ? 'You' : chat.assignee}` : 'Unassigned'}
              </Text>
            )}
            <View style={{ flex: 1 }}>
              <Badge tone={chat.status === 'open' ? 'success' : chat.status === 'pending' ? 'warning' : 'neutral'} label={chat.status_label} />
            </View>
            {acts ? (
              <Pressable
                accessibilityRole="button"
                accessibilityState={{ busy: working }}
                onPress={() => void act('status', { status: chat.status === 'resolved' ? 'open' : 'resolved' })}
                style={[s.outline, working ? { opacity: 0.55 } : null]}
              >
                <Icon name={chat.status === 'resolved' ? 'replay' : 'check'} size={18} color={chat.status === 'resolved' ? colors.ink2 : colors.successText} />
                <Text style={styles.label}>{chat.status === 'resolved' ? 'Reopen' : 'Resolve'}</Text>
              </Pressable>
            ) : null}
          </View>
        ) : null}
        {lost ? (
          <View style={{ padding: 12 }}>
            <Alert tone={chat ? 'warning' : 'danger'} text={lost} />
          </View>
        ) : null}

        {!chat ? (
          lost ? null : (
            <Loading />
          )
        ) : (
          <FlatList
            data={newestFirst(chat.messages)}
            inverted
            keyExtractor={(b) => b.id}
            contentContainerStyle={{ padding: 14, gap: 12 }}
            keyboardShouldPersistTaps="handled"
            ListFooterComponent={chat.earlier ? <Text style={s.activity}>Earlier messages are in Chatwoot.</Text> : undefined}
            renderItem={({ item }) => (
              <View style={{ gap: 12 }}>
                {item.day ? (
                  <View style={s.day}>
                    <Text style={[styles.muted, { fontSize: 12, fontWeight: '600' }]}>{item.day}</Text>
                  </View>
                ) : null}
                <Message bubble={item} server={server} token={token} onPhoto={setPhoto} onOpen={(f) => void open(f)} />
              </View>
            )}
          />
        )}

        {chat && reply ? (
          <View style={s.composer}>
            {error ? <Alert text={error} /> : null}
            {warning ? <Alert tone="warning" text={warning} /> : null}
            {!reply.may_reply ? (
              <View style={s.told}>
                <Icon name="info-outline" size={18} color={colors.ink3} />
                <Text style={[styles.muted, { flex: 1 }]}>{'You can read this chat. Replying needs the "Reply to customers" permission.'}</Text>
              </View>
            ) : !reply.has_token ? (
              <TokenBox chatId={id} onSaved={show} />
            ) : (
              <>
                <View style={{ flexDirection: 'row', gap: 20 }} accessibilityRole="tablist">
                  <ModeTab label="Reply" on={mode === 'reply'} onPress={() => setMode('reply')} />
                  <ModeTab label="Private note" icon on={mode === 'note'} onPress={() => setMode('note')} />
                </View>
                {mode === 'reply' && reply.window_closed ? (
                  <>
                    <Alert tone="warning" icon="schedule" text={`${chat.name} last wrote more than 24 hours ago. Choose a WhatsApp template to write to them again.`} />
                    <Button icon="description" label="Choose a template" onPress={() => router.push(`/customers/template/${id}`)} />
                  </>
                ) : (
                  <>
                    {mode === 'reply' && chat.status === 'resolved' ? (
                      <Text style={styles.muted}>This chat is resolved. Your reply opens it again.</Text>
                    ) : mode === 'reply' && reply.bot_answering ? (
                      <Alert tone="info" icon="smart-toy" text="The bot is answering this chat. Your reply takes it over." />
                    ) : null}
                    {file ? (
                      <View style={s.chip}>
                        <Icon name={file.type.startsWith('image/') ? 'image' : 'description'} size={18} color={colors.ink2} />
                        <Text style={[styles.bodySm, { flex: 1, color: colors.ink }]} numberOfLines={1}>
                          {file.name}
                        </Text>
                        <Pressable accessibilityRole="button" accessibilityLabel="Remove the file" disabled={sending} onPress={() => setFile(null)} hitSlop={8} style={{ padding: 6 }}>
                          <Icon name="close" size={18} color={colors.ink3} />
                        </Pressable>
                      </View>
                    ) : null}
                    <View style={{ flexDirection: 'row', alignItems: 'flex-end', gap: 6 }}>
                      <Pressable accessibilityRole="button" accessibilityLabel="Attach a photo or file" disabled={sending} onPress={() => setSheet('attach')} style={s.round}>
                        <Icon name="attach-file" size={24} color={colors.ink2} />
                      </Pressable>
                      <TextInput
                        value={text}
                        onChangeText={setText}
                        placeholder={mode === 'note' ? 'Write a private note' : 'Write a reply'}
                        placeholderTextColor={colors.ink3}
                        multiline
                        maxLength={reply.max_length}
                        style={[s.input, mode === 'note' ? { backgroundColor: colors.warningBg } : null]}
                        accessibilityLabel={mode === 'note' ? 'Private note' : 'Reply'}
                      />
                      <Pressable
                        accessibilityRole="button"
                        accessibilityLabel={mode === 'note' ? 'Add note' : 'Send'}
                        accessibilityState={{ busy: sending, disabled: sending || (!text.trim() && !file) }}
                        disabled={sending || (!text.trim() && !file)}
                        onPress={() => void send()}
                        style={[s.send, !sending && !text.trim() && !file ? { opacity: 0.45 } : null]}
                      >
                        {sending ? <ActivityIndicator color={colors.onIris} /> : <Icon name="send" size={20} color={colors.onIris} />}
                      </Pressable>
                    </View>
                    <Text style={[styles.muted, { fontSize: 12, textAlign: 'center' }]} numberOfLines={1}>
                      {mode === 'note' ? 'Only staff see this note' : `Sent as ${reply.sender} on ${chat.channel_label}`}
                    </Text>
                  </>
                )}
              </>
            )}
          </View>
        ) : null}
      </KeyboardAvoidingView>

      <Sheet open={sheet === 'menu'} onClose={() => setSheet(null)}>
        {chat && chat.status !== 'pending' ? (
          <SheetRow
            icon={reply?.bot_inbox ? 'smart-toy' : 'schedule'}
            label={reply?.bot_inbox ? 'Give back to the bot' : 'Mark as pending'}
            onPress={() => {
              setSheet(null);
              void act('status', { status: 'pending' });
            }}
          />
        ) : null}
        {chat && chat.status !== 'open' ? (
          <SheetRow
            icon="replay"
            label={chat.status === 'resolved' ? 'Reopen' : 'Mark as open'}
            onPress={() => {
              setSheet(null);
              void act('status', { status: 'open' });
            }}
          />
        ) : null}
      </Sheet>

      <Sheet open={sheet === 'people'} title="Who has this chat" onClose={() => setSheet(null)}>
        {(reply?.people.length ?? 0) > 7 ? (
          <TextInput value={find} onChangeText={setFind} placeholder="Find a colleague" placeholderTextColor={colors.ink3} style={[styles.input, { marginBottom: 6 }]} accessibilityLabel="Find a colleague" autoCorrect={false} />
        ) : null}
        <ScrollView style={{ flexShrink: 1 }} keyboardShouldPersistTaps="handled">
          {people.map((p) => {
            const on = p.id === reply?.assignee_id;
            return (
              <SheetRow
                key={p.id}
                label={p.me ? (on ? 'You' : 'Assign to me') : p.name}
                icon={p.me && !on ? 'person-add' : 'person-outline'}
                selected={on}
                onPress={() => {
                  setSheet(null);
                  if (!on) void act('assign', { user_id: p.id });
                }}
              />
            );
          })}
          <Text style={[styles.muted, { padding: 8, fontSize: 13 }]}>Colleagues who saved their Chatwoot token and see this chat.</Text>
          {chat?.assignee ? (
            <SheetRow
              icon="person-remove"
              danger
              label="Unassign"
              onPress={() => {
                setSheet(null);
                void act('assign', { user_id: null });
              }}
            />
          ) : null}
        </ScrollView>
      </Sheet>

      <Sheet open={sheet === 'attach'} title="Attach" onClose={() => setSheet(null)}>
        <SheetRow icon="photo-camera" label="Take a photo" onPress={() => afterClosing(() => setSheet(null), () => void takePhoto(true))} />
        <SheetRow icon="image" label="Choose a photo" onPress={() => afterClosing(() => setSheet(null), () => void takePhoto(false))} />
        <SheetRow icon="description" label="Choose a file" onPress={() => afterClosing(() => setSheet(null), () => void chooseFile())} />
        <Text style={[styles.muted, { padding: 8, fontSize: 13 }]}>PDF, Word, Excel, audio or MP4 video, up to 15 MB.</Text>
      </Sheet>

      <Modal visible={!!photo} transparent animationType="fade" onRequestClose={() => setPhoto(null)}>
        <SafeAreaView style={s.viewer}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
            <Pressable accessibilityRole="button" accessibilityLabel="Close the photo" onPress={() => setPhoto(null)} style={s.viewerButton}>
              <Icon name="close" size={26} color="#FFFFFF" />
            </Pressable>
            <Pressable accessibilityRole="button" accessibilityLabel="Save or share the photo" onPress={() => photo && afterClosing(() => setPhoto(null), () => void open(photo))} style={s.viewerButton}>
              <Icon name="ios-share" size={24} color="#FFFFFF" />
            </Pressable>
          </View>
          {photo ? <Image source={source(photo, server, token)} style={{ flex: 1 }} resizeMode="contain" accessibilityLabel={photo.name} /> : null}
        </SafeAreaView>
      </Modal>
    </SafeAreaView>
  );
}

/** A photo comes through the ERP, so it needs the sign-in token. */
function source(file: ChatFile, server: string | null, token: string | null) {
  return { uri: `${server}${file.url}`, headers: { Authorization: `Bearer ${token}` } };
}

function Message({
  bubble: b,
  server,
  token,
  onPhoto,
  onOpen,
}: {
  bubble: Bubble;
  server: string | null;
  token: string | null;
  onPhoto: (file: ChatFile) => void;
  onOpen: (file: ChatFile) => void;
}) {
  if (b.kind === 'activity') return <Text style={s.activity}>{`${b.content} · ${b.time}`}</Text>;
  const note = b.kind === 'note';
  const ours = b.kind === 'outgoing';
  const ink = ours ? colors.onIris : colors.ink;
  const quiet = note ? colors.warningText : ours ? colors.onIris : colors.ink3;
  return (
    <View style={[{ maxWidth: '84%', gap: 4 }, note || ours ? { alignSelf: 'flex-end', alignItems: 'flex-end' } : { alignSelf: 'flex-start' }]}>
      {ours && b.sender ? <Text style={[styles.muted, { fontSize: 12, marginRight: 4 }]}>{b.sender}</Text> : null}
      <View style={[s.bubble, note ? s.note : ours ? s.ours : s.theirs]}>
        {note ? (
          <View style={{ flexDirection: 'row', alignItems: 'center', gap: 5 }}>
            <Icon name="lock-outline" size={14} color={colors.warningText} />
            <Text style={{ flexShrink: 1, fontSize: 12, fontWeight: '600', color: colors.warningText }}>{['Private note', b.sender].filter(Boolean).join(' · ')}</Text>
          </View>
        ) : null}
        {b.files.map((f) =>
          f.type === 'image' ? (
            <Photo key={f.url} file={f} server={server} token={token} color={ink} onPress={() => onPhoto(f)} onOpen={() => onOpen(f)} />
          ) : (
            <FileRow key={f.url} file={f} color={ink} onPress={() => onOpen(f)} />
          ),
        )}
        {b.content ? (
          <Text selectable style={{ fontSize: 15, lineHeight: 21, color: ink }}>
            {b.content}
          </Text>
        ) : null}
        <Text style={{ alignSelf: 'flex-end', fontSize: 11, lineHeight: 14, color: quiet, opacity: ours ? 0.75 : 1 }}>{b.time}</Text>
      </View>
      {b.failed ? (
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 4 }}>
          <Icon name="error-outline" size={14} color={colors.dangerText} />
          <Text style={{ fontSize: 12, fontWeight: '600', color: colors.dangerText }}>Not delivered</Text>
        </View>
      ) : null}
    </View>
  );
}

function Photo({ file, server, token, color, onPress, onOpen }: { file: ChatFile; server: string | null; token: string | null; color: string; onPress: () => void; onOpen: () => void }) {
  const [broken, setBroken] = useState(false);
  if (broken) return <FileRow file={file} color={color} onPress={onOpen} />;
  return (
    <Pressable accessibilityRole="imagebutton" accessibilityLabel={`Photo: ${file.name}`} onPress={onPress}>
      <Image source={source(file, server, token)} style={s.photo} onError={() => setBroken(true)} />
    </Pressable>
  );
}

function FileRow({ file, color, onPress }: { file: ChatFile; color: string; onPress: () => void }) {
  const icon = file.type === 'audio' ? 'audiotrack' : file.type === 'video' ? 'videocam' : file.type === 'image' ? 'image' : 'description';
  return (
    <Pressable accessibilityRole="button" accessibilityLabel={`Open ${file.name}`} onPress={onPress} style={s.file}>
      <Icon name={icon} size={20} color={color} />
      <Text style={[styles.label, { flexShrink: 1, color, textDecorationLine: 'underline' }]} numberOfLines={2}>
        {file.name}
      </Text>
    </Pressable>
  );
}

function ModeTab({ label, on, icon = false, onPress }: { label: string; on: boolean; icon?: boolean; onPress: () => void }) {
  return (
    <Pressable accessibilityRole="tab" accessibilityState={{ selected: on }} onPress={onPress} style={[s.mode, on ? { borderBottomColor: colors.iris } : null]}>
      {icon ? <Icon name="lock-outline" size={15} color={on ? colors.ink : colors.ink3} /> : null}
      <Text style={[styles.label, { color: on ? colors.ink : colors.ink3 }]}>{label}</Text>
    </Pressable>
  );
}

/** Asked once: replies go out under the person's own Chatwoot name. */
function TokenBox({ chatId, onSaved }: { chatId: string; onSaved: (chat: OpenChat) => void }) {
  const { api } = useSession();
  const [value, setValue] = useState('');
  const [problem, setProblem] = useState<string | undefined>();
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    setProblem(undefined);
    try {
      onSaved(await api<OpenChat>('POST', `/conversations/${chatId}/token`, { json: { token: value.trim() } }));
    } catch (e) {
      setProblem(e instanceof OfflineError ? e.message : why(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <View style={{ gap: 10, paddingVertical: 6 }}>
      <Text style={styles.h3}>Add your Chatwoot access token to reply</Text>
      <Text style={styles.bodySm}>Your replies go out under your own name. In Chatwoot, open Profile settings and copy your access token.</Text>
      <Field label="Access token" value={value} onChangeText={setValue} secureTextEntry autoCapitalize="none" autoCorrect={false} autoComplete="off" error={problem} />
      <Button label="Save token" onPress={() => void save()} busy={busy} disabled={!value.trim()} />
    </View>
  );
}

const s = StyleSheet.create({
  headerButton: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
  bar: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: 14, paddingVertical: 4, minHeight: 52, borderBottomWidth: 1, borderBottomColor: colors.line, backgroundColor: colors.canvas },
  assigned: { flexDirection: 'row', alignItems: 'center', gap: 2, minHeight: 44, flexShrink: 1 },
  outline: { flexDirection: 'row', alignItems: 'center', gap: 6, minHeight: 44, paddingHorizontal: 12, borderRadius: 10, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface },
  day: { alignSelf: 'center', paddingHorizontal: 12, paddingVertical: 4, borderRadius: radius.pill, backgroundColor: colors.sunken },
  activity: { textAlign: 'center', fontSize: 13, lineHeight: 18, color: colors.ink3, paddingHorizontal: 16 },
  bubble: { paddingHorizontal: 13, paddingVertical: 9, borderRadius: 16, gap: 6 },
  ours: { backgroundColor: colors.iris, borderTopRightRadius: 5 },
  theirs: { backgroundColor: colors.surface, borderTopLeftRadius: 5, borderWidth: 1, borderColor: colors.line },
  note: { backgroundColor: colors.warningBg, borderTopRightRadius: 5 },
  photo: { width: 224, height: 164, borderRadius: 10, backgroundColor: colors.sunken },
  file: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 36 },
  composer: { backgroundColor: colors.surface, borderTopWidth: 1, borderTopColor: colors.line, paddingHorizontal: 12, paddingTop: 4, paddingBottom: 8, gap: 8 },
  told: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 8 },
  mode: { flexDirection: 'row', alignItems: 'center', gap: 5, minHeight: 44, borderBottomWidth: 2, borderBottomColor: 'transparent' },
  chip: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingLeft: 12, paddingRight: 4, minHeight: 40, borderRadius: 10, backgroundColor: colors.sunken },
  round: { width: 44, height: 44, borderRadius: 22, alignItems: 'center', justifyContent: 'center' },
  input: { flex: 1, minHeight: 44, maxHeight: 130, paddingHorizontal: 16, paddingTop: 11, paddingBottom: 11, borderRadius: 22, backgroundColor: colors.sunken, fontSize: 15, lineHeight: 21, color: colors.ink },
  send: { width: 44, height: 44, borderRadius: 22, backgroundColor: colors.iris, alignItems: 'center', justifyContent: 'center' },
  viewer: { flex: 1, backgroundColor: '#0A0A0B' },
  viewerButton: { width: 56, height: 56, alignItems: 'center', justifyContent: 'center' },
});
