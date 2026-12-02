/** New claim (design: app.expense_new): a receipt photo from the camera, the amount, the
 * category, the date and what it was. It's sent for approval straight away. */

import * as ImagePicker from 'expo-image-picker';
import { router } from 'expo-router';
import { useState } from 'react';
import { Image, Pressable, StyleSheet, Text, View } from 'react-native';

import { DateField } from '../../components/DateField';
import { Alert, Button, Field, Icon, Loading, Screen, styles } from '../../components/ui';
import { ApiError, messageOf } from '../../lib/api';
import type { QueuedPhoto } from '../../lib/clockQueue';
import { money } from '../../lib/money';
import { useSession } from '../../lib/session';
import { colors, radius } from '../../lib/theme';
import { useApi } from '../../lib/useApi';

type Category = { id: string; name: string; receipt_above: string; claim_limit: string | null };

const today = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

export default function NewClaim() {
  const { api } = useSession();
  const { data, error, loading } = useApi<{ categories: Category[] }>('/expenses/categories');
  const [photo, setPhoto] = useState<QueuedPhoto | null>(null);
  const [amount, setAmount] = useState('');
  const [categoryId, setCategoryId] = useState('');
  const [date, setDate] = useState(today());
  const [description, setDescription] = useState('');
  const [noReceipt, setNoReceipt] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const category = data?.categories.find((c) => c.id === categoryId);
  const receiptNeeded = !photo && category && Number(amount || 0) > Number(category.receipt_above);

  const shoot = async (camera: boolean) => {
    const permission = camera ? await ImagePicker.requestCameraPermissionsAsync() : await ImagePicker.requestMediaLibraryPermissionsAsync();
    if (!permission.granted) {
      setErrors({ receipt: camera ? 'Allow the camera to photograph the receipt.' : 'Allow access to your photos.' });
      return;
    }
    const options: ImagePicker.ImagePickerOptions = { mediaTypes: ['images'], quality: 0.7 };
    const result = camera ? await ImagePicker.launchCameraAsync(options) : await ImagePicker.launchImageLibraryAsync(options);
    if (result.canceled) return;
    const asset = result.assets[0];
    setPhoto({ uri: asset.uri, name: asset.fileName ?? 'receipt.jpg', type: asset.mimeType ?? 'image/jpeg' });
  };

  const send = async () => {
    setBusy(true);
    setErrors({});
    const form = new FormData();
    form.append('date', date);
    form.append('category_id', categoryId);
    form.append('description', description);
    form.append('amount', amount);
    if (!photo && noReceipt) form.append('no_receipt_reason', noReceipt);
    if (photo) form.append('receipt', photo as unknown as Blob);
    try {
      const doc = await api<{ id: string }>('POST', '/expenses/claims', { form });
      router.replace(`/expenses/${doc.id}`);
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
      {photo ? (
        <View style={{ gap: 8 }}>
          <Image source={{ uri: photo.uri }} style={s.photo} resizeMode="cover" accessibilityLabel="The receipt" />
          <Button variant="secondary" icon="photo-camera" label="Retake" onPress={() => void shoot(true)} />
        </View>
      ) : (
        <View style={{ flexDirection: 'row', gap: 10 }}>
          <Pressable accessibilityRole="button" onPress={() => void shoot(true)} style={[s.shoot, { flex: 2 }]}>
            <Icon name="photo-camera" size={32} color={colors.iris} />
            <Text style={[styles.label, { color: colors.iris, fontWeight: '600' }]}>Photograph the receipt</Text>
          </Pressable>
          <Pressable accessibilityRole="button" onPress={() => void shoot(false)} style={[s.shoot, { flex: 1 }]}>
            <Icon name="photo-library" size={28} color={colors.ink2} />
            <Text style={styles.label}>From photos</Text>
          </Pressable>
        </View>
      )}
      {errors.receipt || errors.file ? <Text style={styles.error}>{errors.receipt ?? errors.file}</Text> : null}

      <Field label="Amount (₦)" value={amount} onChangeText={setAmount} keyboardType="decimal-pad" placeholder="0.00" error={errors.amount} hint={amount && Number(amount) ? money(amount) : undefined} />

      <View style={{ gap: 8 }}>
        <Text style={styles.label}>Category</Text>
        <View style={s.chips}>
          {(data?.categories ?? []).map((c) => {
            const on = c.id === categoryId;
            return (
              <Pressable
                key={c.id}
                accessibilityRole="radio"
                accessibilityState={{ selected: on }}
                onPress={() => setCategoryId(c.id)}
                style={[s.chip, on ? { backgroundColor: colors.irisTint, borderColor: colors.iris } : null]}
              >
                <Text style={[styles.label, { color: on ? colors.iris : colors.ink }]}>{c.name}</Text>
              </Pressable>
            );
          })}
        </View>
        {errors.category_id ? <Text style={styles.error}>{errors.category_id}</Text> : null}
      </View>

      <DateField label="Date" value={date} onChange={setDate} maximum={today()} error={errors.day ?? errors.date} />
      <Field label="What was it for?" value={description} onChangeText={setDescription} maxLength={200} placeholder="Taxi to the client's office" error={errors.description} />
      {receiptNeeded ? (
        <Field
          label="No receipt? Say why"
          value={noReceipt}
          onChangeText={setNoReceipt}
          maxLength={200}
          hint={`${category?.name} needs a receipt above ${money(category?.receipt_above)}.`}
        />
      ) : null}
      {errors.form ? <Alert text={errors.form} /> : null}
      <Button icon="send" label="Send for approval" onPress={() => void send()} busy={busy} disabled={!amount || !categoryId || !description.trim()} />
    </Screen>
  );
}

const s = StyleSheet.create({
  photo: { width: '100%', height: 260, borderRadius: radius.lg, backgroundColor: colors.sunken },
  shoot: {
    minHeight: 140,
    borderRadius: radius.lg,
    borderWidth: 2,
    borderStyle: 'dashed',
    borderColor: colors.line,
    backgroundColor: colors.surface,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    padding: 12,
  },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: { minHeight: 40, paddingHorizontal: 14, borderRadius: radius.pill, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface, justifyContent: 'center' },
});
