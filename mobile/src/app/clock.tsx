/** Clock in or out (design: app.clock): the shift, where the phone is against the branch's
 * geofence, a photo when the branch asks for one, and the offline banner when there's no
 * signal ("it will be sent when you're back online"). */

import * as ImagePicker from 'expo-image-picker';
import { router } from 'expo-router';
import { useNetworkState } from 'expo-network';
import { useEffect, useState } from 'react';
import { Image, Pressable, StyleSheet, Text, View } from 'react-native';

import { Alert, Badge, Button, Card, Icon, Screen, styles } from '../components/ui';
import { messageOf } from '../lib/api';
import { currentPosition, metresBetween, useClock, type Position } from '../lib/clock';
import type { QueuedPhoto } from '../lib/clockQueue';
import { clockTime, distance, longToday, minutes } from '../lib/format';
import { colors, radius, space, type } from '../lib/theme';

function useNow(): Date {
  const [now, setNow] = useState(new Date());
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(timer);
  }, []);
  return now;
}

export default function Clock() {
  const { today, clockedIn, clock, queue, rejected, dismissRejected, sync } = useClock();
  const network = useNetworkState();
  const now = useNow();
  const [position, setPosition] = useState<Position | null | undefined>(undefined);
  const [photo, setPhoto] = useState<QueuedPhoto | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const offline = network.isConnected === false || network.isInternetReachable === false;
  const action: 'in' | 'out' = clockedIn ? 'out' : 'in';
  const day = today?.day;
  const fence = today?.geofence;
  const needsPhoto = action === 'in' && !!today?.needs_photo;

  useEffect(() => {
    void currentPosition().then(setPosition);
  }, []);

  const metres =
    position && fence ? metresBetween(position, { latitude: Number(fence.latitude), longitude: Number(fence.longitude) }) : null;
  const inside = metres !== null && fence ? metres <= fence.radius_m : null;

  const takePhoto = async () => {
    const permission = await ImagePicker.requestCameraPermissionsAsync();
    if (!permission.granted) {
      setError('Allow the camera so you can take the clock-in photo.');
      return;
    }
    const result = await ImagePicker.launchCameraAsync({ mediaTypes: ['images'], quality: 0.6, cameraType: ImagePicker.CameraType.front });
    if (result.canceled) return;
    const asset = result.assets[0];
    setPhoto({ uri: asset.uri, name: asset.fileName ?? 'clock-in.jpg', type: asset.mimeType ?? 'image/jpeg' });
  };

  const submit = async () => {
    if (needsPhoto && !photo) {
      setError('Take a photo to clock in.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await clock(action, photo ?? undefined);
      const verb = action === 'in' ? 'Clocked in' : 'Clocked out';
      setDone(result === 'kept' ? `${verb}. It's kept on this phone and will be sent when you're back online.` : `${verb}.`);
      setPhoto(null);
      setTimeout(() => router.back(), 1200);
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };

  const seconds = String(now.getSeconds()).padStart(2, '0');
  const worked =
    clockedIn && day?.clock_in ? minutes(Math.floor((now.getTime() - new Date(day.clock_in).getTime()) / 60_000)) : null;

  return (
    <Screen edges={['bottom']}>
      <View style={{ gap: space.sm }}>
        <Text style={styles.overline}>TODAY</Text>
        <Text style={styles.h1}>{longToday(now)}</Text>
        {day?.shift ? (
          <View style={s.shift}>
            <View style={s.shiftIcon}>
              <Icon name="schedule" size={20} color={colors.onIris} />
            </View>
            <View style={{ flex: 1 }}>
              <Text style={[styles.label, { fontWeight: '600' }]}>
                {day.shift.name}
                {today?.branch ? ` · ${today.branch}` : ''}
              </Text>
              <Text style={styles.muted}>
                {clockTime(day.shift.start)} – {clockTime(day.shift.end)}
              </Text>
            </View>
          </View>
        ) : (
          <Text style={styles.muted}>No shift today{today?.branch ? ` · ${today.branch}` : ''}</Text>
        )}
      </View>

      {offline ? (
        <Alert
          tone={today?.offline.allowed ? 'info' : 'warning'}
          icon="wifi-off"
          text={
            today?.offline.allowed
              ? `You're offline. Clock ${action} here and it will be kept on this phone and sent when you're back online (within ${today.offline.limit_hours} hours).`
              : "You're offline, and clocking in without signal isn't switched on. Try again when you have signal."
          }
        />
      ) : null}
      {queue.length ? (
        <Alert
          tone="info"
          icon="cloud-upload"
          text={`${queue.length === 1 ? 'One clock event is' : `${queue.length} clock events are`} waiting to be sent.`}
        />
      ) : null}
      {rejected.map((r) => (
        <View key={r.event.id} style={{ gap: space.sm }}>
          <Alert text={`Your clock-${r.event.action} at ${clockTime(r.event.recordedAt)} wasn't accepted: ${r.message}`} />
          <View style={styles.row}>
            <Button variant="secondary" label="Request a correction" onPress={() => router.push('/correction')} />
            <Button variant="ghost" label="Dismiss" onPress={dismissRejected} />
          </View>
        </View>
      ))}

      <Card style={{ alignItems: 'center', borderRadius: 24 }}>
        <View style={{ alignItems: 'center' }}>
          <Text style={s.time}>
            {clockTime(now.toISOString())}
            <Text style={s.seconds}>:{seconds}</Text>
          </Text>
          {worked ? <Badge tone="success" label={`Working · ${worked} so far`} /> : null}
        </View>
        <View style={s.halo}>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={action === 'in' ? 'Clock in now' : 'Clock out now'}
            onPress={busy || done ? undefined : submit}
            style={({ pressed }) => [s.big, action === 'out' ? { backgroundColor: colors.ink } : null, pressed ? { transform: [{ scale: 0.96 }] } : null]}
          >
            <Icon name={done ? 'check-circle' : 'fingerprint'} size={36} color={colors.onIris} />
            <Text style={s.bigLabel}>{busy ? 'Recording…' : action === 'in' ? 'Clock in' : 'Clock out'}</Text>
            <Text style={s.bigHint}>{done ? 'DONE' : 'TAP TO RECORD'}</Text>
          </Pressable>
        </View>

        <View style={{ alignSelf: 'stretch', gap: 10 }}>
          <View style={s.check}>
            <View style={[s.checkIcon, { backgroundColor: inside === false ? colors.warningBg : colors.successBg }]}>
              <Icon name="near-me" size={18} color={inside === false ? colors.warningText : colors.successText} />
            </View>
            <View style={{ flex: 1 }}>
              <Text style={[styles.label, { fontWeight: '600' }]}>
                {position === undefined
                  ? 'Finding your location…'
                  : position === null
                    ? 'Location not available'
                    : fence
                      ? inside
                        ? `You're at ${today?.branch ?? 'your branch'}`
                        : `About ${distance(metres)} from ${today?.branch ?? 'your branch'}`
                      : 'Location found'}
              </Text>
              <Text style={styles.muted}>
                {position === null
                  ? fence
                    ? offline
                      ? 'Without signal, it will be sent without a location.'
                      : 'Allow location so we can check you’re at your branch.'
                    : 'Your branch doesn’t check where you are.'
                  : fence && metres !== null
                    ? `${distance(metres)} from the branch · within ${fence.radius_m} m is on site`
                    : 'Recorded with your clock-in.'}
              </Text>
            </View>
          </View>
          {needsPhoto ? (
            <View style={s.check}>
              {photo ? (
                <Image source={{ uri: photo.uri }} style={s.thumb} accessibilityLabel="Your clock-in photo" />
              ) : (
                <View style={[s.checkIcon, { backgroundColor: colors.irisTint }]}>
                  <Icon name="photo-camera" size={18} color={colors.iris} />
                </View>
              )}
              <View style={{ flex: 1 }}>
                <Text style={[styles.label, { fontWeight: '600' }]}>{photo ? 'Photo taken' : 'Photo needed'}</Text>
                <Text style={styles.muted}>Your branch asks for a photo when you clock in.</Text>
              </View>
              <Pressable accessibilityRole="button" onPress={takePhoto} style={s.retake}>
                <Text style={[styles.label, { fontSize: 12 }]}>{photo ? 'Retake' : 'Take photo'}</Text>
              </Pressable>
            </View>
          ) : null}
        </View>
      </Card>

      {error ? <Alert text={error} /> : null}
      {done ? <Alert tone="success" text={done} /> : null}
      {queue.length && !offline ? <Button variant="secondary" icon="sync" label="Send now" onPress={() => void sync()} /> : null}
    </Screen>
  );
}

const s = StyleSheet.create({
  shift: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 12, borderRadius: radius.md, backgroundColor: colors.irisTint },
  shiftIcon: { width: 36, height: 36, borderRadius: 10, backgroundColor: colors.iris, alignItems: 'center', justifyContent: 'center' },
  time: { fontSize: 54, lineHeight: 60, fontWeight: '700', color: colors.ink, fontVariant: ['tabular-nums'] },
  seconds: { ...type.h3, color: colors.ink3 },
  halo: {
    width: 176,
    height: 176,
    borderRadius: 88,
    backgroundColor: colors.irisTint,
    alignItems: 'center',
    justifyContent: 'center',
    marginVertical: space.sm,
  },
  big: {
    width: 144,
    height: 144,
    borderRadius: 72,
    backgroundColor: colors.iris,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 2,
    shadowColor: colors.iris,
    shadowOpacity: 0.38,
    shadowRadius: 14,
    shadowOffset: { width: 0, height: 12 },
    elevation: 6,
  },
  bigLabel: { ...type.h2, fontWeight: '700', color: colors.onIris },
  bigHint: { fontSize: 10, letterSpacing: 0.8, color: colors.onIris, opacity: 0.8 },
  check: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 12, borderRadius: radius.md, backgroundColor: colors.sunken },
  checkIcon: { width: 32, height: 32, borderRadius: 8, alignItems: 'center', justifyContent: 'center' },
  thumb: { width: 36, height: 36, borderRadius: 18 },
  retake: { height: 32, paddingHorizontal: 10, borderRadius: 8, backgroundColor: colors.surface, justifyContent: 'center' },
});
