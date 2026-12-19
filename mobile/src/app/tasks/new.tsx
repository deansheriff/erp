/** New task (design: app.task_new): choose an agent, say what it should do, and add photos
 * (a receipt, an invoice, a CV) from the camera or the library. PDFs and other files are
 * attached on the web. */

import * as ImagePicker from 'expo-image-picker';
import { router } from 'expo-router';
import { useState } from 'react';
import { Image, Pressable, StyleSheet, Text, View } from 'react-native';

import { Alert, Button, Field, Icon, Loading, Screen, styles } from '../../components/ui';
import type { TaskList } from '../../lib/agents';
import { ApiError, messageOf } from '../../lib/api';
import type { QueuedPhoto } from '../../lib/clockQueue';
import { useSession } from '../../lib/session';
import { colors, radius, shadow } from '../../lib/theme';
import { useApi } from '../../lib/useApi';

export default function NewTask() {
  const { api } = useSession();
  const { data, error, loading } = useApi<TaskList>('/agents/tasks?tab=working');
  const [picked, setAgentId] = useState('');
  const [request, setRequest] = useState('');
  const [photos, setPhotos] = useState<QueuedPhoto[]>([]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  // With one agent, it's chosen already.
  const agentId = picked || (data?.agents.length === 1 ? data.agents[0].id : '');

  const room = (data?.max_files ?? 5) - photos.length;

  const add = async (camera: boolean) => {
    const permission = camera ? await ImagePicker.requestCameraPermissionsAsync() : await ImagePicker.requestMediaLibraryPermissionsAsync();
    if (!permission.granted) {
      setErrors({ files: camera ? 'Allow the camera to take a photo.' : 'Allow access to your photos.' });
      return;
    }
    const options: ImagePicker.ImagePickerOptions = { mediaTypes: ['images'], quality: 0.7, allowsMultipleSelection: !camera, selectionLimit: room };
    const result = camera ? await ImagePicker.launchCameraAsync(options) : await ImagePicker.launchImageLibraryAsync(options);
    if (result.canceled) return;
    const picked = result.assets.map((a, i) => ({ uri: a.uri, name: a.fileName ?? `photo-${photos.length + i + 1}.jpg`, type: a.mimeType ?? 'image/jpeg' }));
    setPhotos((current) => [...current, ...picked].slice(0, data?.max_files ?? 5));
    setErrors({});
  };

  const give = async () => {
    setBusy(true);
    setErrors({});
    const form = new FormData();
    form.append('agent_id', agentId);
    form.append('request', request);
    for (const p of photos) form.append('files', p as unknown as Blob);
    try {
      const made = await api<{ id: string }>('POST', '/agents/tasks', { form });
      router.replace(`/tasks/${made.id}`);
    } catch (e) {
      setErrors(e instanceof ApiError && Object.keys(e.fields).length ? e.fields : { form: messageOf(e) });
    } finally {
      setBusy(false);
    }
  };

  if (loading) return <Loading />;
  return (
    <Screen edges={['bottom']}>
      {error ? <Alert text={error} /> : null}
      {data ? (
        <>
          {data.problem ? <Alert tone="warning" text={data.problem} /> : null}
          <Text style={styles.overline}>WHO SHOULD DO IT</Text>
          {data.agents.map((a) => {
            const on = a.id === agentId;
            return (
              <Pressable
                key={a.id}
                accessibilityRole="radio"
                accessibilityState={{ checked: on }}
                onPress={() => setAgentId(a.id)}
                style={[s.agent, on ? { borderColor: colors.iris, backgroundColor: colors.irisTint } : null]}
              >
                <View style={[s.tile, on ? { backgroundColor: colors.iris } : null]}>
                  <Icon name="smart-toy" size={20} color={on ? colors.onIris : colors.iris} />
                </View>
                <View style={{ flex: 1, minWidth: 0, gap: 2 }}>
                  <Text style={[styles.label, { fontWeight: '600' }]}>
                    {a.name} — {a.job}
                  </Text>
                  {a.areas.length ? <Text style={[styles.muted, { fontSize: 12 }]}>Can work on: {a.areas.join(', ')}</Text> : null}
                </View>
                <Icon name={on ? 'radio-button-checked' : 'radio-button-unchecked'} size={22} color={on ? colors.iris : colors.ink3} />
              </Pressable>
            );
          })}
          {errors.agent_id ? <Text style={styles.error}>{errors.agent_id}</Text> : null}

          <Field
            label="What should it do?"
            value={request}
            onChangeText={setRequest}
            multiline
            maxLength={8000}
            placeholder="Draft a bill from this invoice and match it to the purchase order"
            error={errors.request}
          />

          <View style={{ gap: 8 }}>
            <Text style={styles.fieldLabel}>Photos</Text>
            {photos.length ? (
              <View style={s.thumbs}>
                {photos.map((p, i) => (
                  <View key={p.uri}>
                    <Image source={{ uri: p.uri }} style={s.thumb} accessibilityLabel={`Photo ${i + 1}`} />
                    <Pressable accessibilityRole="button" accessibilityLabel={`Remove photo ${i + 1}`} onPress={() => setPhotos(photos.filter((x) => x.uri !== p.uri))} style={s.remove}>
                      <Icon name="close" size={14} color={colors.onIris} />
                    </Pressable>
                  </View>
                ))}
              </View>
            ) : null}
            {room > 0 ? (
              <View style={{ flexDirection: 'row', gap: 8 }}>
                <View style={{ flex: 1 }}>
                  <Button variant="secondary" icon="photo-camera" label="Take photo" onPress={() => void add(true)} />
                </View>
                <View style={{ flex: 1 }}>
                  <Button variant="secondary" icon="image" label="Choose photos" onPress={() => void add(false)} />
                </View>
              </View>
            ) : null}
            {errors.files ? (
              <Text style={styles.error}>{errors.files}</Text>
            ) : (
              <Text style={styles.hint}>
                Up to {data.max_files} photos. Kept {data.file_days} days after the task ends. Attach PDFs on the web.
              </Text>
            )}
          </View>

          <Alert tone="info" icon="verified-user" text="The agent drafts; nothing changes until you confirm. Photos are sent to the AI provider." />
          {errors.form ? <Alert text={errors.form} /> : null}
          <Button icon="send" label="Give task" onPress={() => void give()} busy={busy} disabled={!agentId || !request.trim() || !!data.problem || data.tasks_left < 1} />
          <Text style={[styles.muted, { textAlign: 'center' }]}>
            {data.tasks_left} of {data.task_cap} tasks left this month
          </Text>
        </>
      ) : null}
    </Screen>
  );
}

const s = StyleSheet.create({
  agent: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 14, borderRadius: radius.md, backgroundColor: colors.surface, borderWidth: 1.5, borderColor: 'transparent', ...shadow },
  tile: { width: 40, height: 40, borderRadius: radius.md, backgroundColor: colors.irisTint, alignItems: 'center', justifyContent: 'center' },
  thumbs: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  thumb: { width: 76, height: 76, borderRadius: radius.md, backgroundColor: colors.sunken },
  remove: { position: 'absolute', top: -6, right: -6, width: 24, height: 24, borderRadius: 12, backgroundColor: colors.iris, alignItems: 'center', justifyContent: 'center' },
});
