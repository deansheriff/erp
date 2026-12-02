/**
 * Clocking in and out from the phone. Online, the server answers straight away. Without
 * signal, and when the admin has switched offline clock-in on, the event is kept on the
 * phone and sent once it's back online (ADR 0036). Anything the server then refuses is
 * shown, so the person can request a correction.
 */

import { randomUUID } from 'expo-crypto';
import * as Location from 'expo-location';
import * as Network from 'expo-network';
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { AppState } from 'react-native';

import { ApiError, OfflineError } from './api';
import { clockedInAfter, clockFields, flushQueue, type ClockEvent, type QueuedPhoto, type Rejected } from './clockQueue';
import { useSession } from './session';
import { getJson, keys, setJson } from './storage';

export type Day = {
  date: string;
  status: string;
  shift: { name: string; start: string; end: string } | null;
  clock_in: string | null;
  clock_out: string | null;
  late_minutes: number;
  early_minutes: number;
  worked_minutes: number;
  overtime: { minutes: number; status: string } | null;
  leave: string | null;
  leave_part: string | null;
  holiday: string | null;
  photo_taken: boolean;
  distance_m: number | null;
  corrected: boolean;
  pending_correction: boolean;
  offline_in: boolean;
  offline_out: boolean;
};

export type Today = {
  day: Day;
  clocked_in: boolean;
  branch: string | null;
  geofence: { latitude: string; longitude: string; radius_m: number } | null;
  needs_photo: boolean;
  offline: { allowed: boolean; limit_hours: number };
  server_time: string;
};

export type Position = { latitude: number; longitude: number; accuracy?: number };

type ClockState = {
  today: Today | null;
  /** Clocked in as far as the phone knows (counting events not yet sent). */
  clockedIn: boolean;
  queue: ClockEvent[];
  rejected: Rejected[];
  refresh: () => Promise<void>;
  clock: (action: 'in' | 'out', photo?: QueuedPhoto) => Promise<'sent' | 'kept'>;
  sync: () => Promise<void>;
  dismissRejected: () => void;
};

const ClockContext = createContext<ClockState | null>(null);

export function useClock(): ClockState {
  const value = useContext(ClockContext);
  if (!value) throw new Error('useClock outside ClockProvider');
  return value;
}

const TODAY_KEY = 'kx.today';
const LOCATION_TIMEOUT_MS = 10_000;

/** Where the phone is, if the person allowed it (null otherwise, or if it took too long). */
export async function currentPosition(): Promise<Position | null> {
  try {
    const permission = await Location.requestForegroundPermissionsAsync();
    if (!permission.granted) return null;
    const timeout = new Promise<null>((resolve) => setTimeout(() => resolve(null), LOCATION_TIMEOUT_MS));
    const fix = Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced });
    const result = await Promise.race([fix, timeout]);
    if (!result) return null;
    const { latitude, longitude, accuracy } = result.coords;
    return { latitude, longitude, accuracy: accuracy ?? undefined };
  } catch {
    return null;
  }
}

export function metresBetween(a: Position, b: { latitude: number; longitude: number }): number {
  const rad = (d: number) => (d * Math.PI) / 180;
  const dLat = rad(b.latitude - a.latitude);
  const dLng = rad(b.longitude - a.longitude);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(rad(a.latitude)) * Math.cos(rad(b.latitude)) * Math.sin(dLng / 2) ** 2;
  return Math.round(2 * 6_371_000 * Math.asin(Math.sqrt(h)));
}

export function ClockProvider({ children }: { children: React.ReactNode }) {
  const { api, stage, locked } = useSession();
  const [today, setToday] = useState<Today | null>(null);
  const [queue, setQueue] = useState<ClockEvent[]>([]);
  const [rejected, setRejected] = useState<Rejected[]>([]);
  const syncing = useRef(false);
  const ready = stage === 'signed-in' && !locked;

  const saveQueue = useCallback(async (next: ClockEvent[]) => {
    setQueue(next);
    await setJson(keys.queue, next);
  }, []);

  const refresh = useCallback(async () => {
    try {
      const fresh = await api<Today>('GET', '/attendance/today');
      setToday(fresh);
      await setJson(TODAY_KEY, fresh);
    } catch (error) {
      if (error instanceof OfflineError) {
        setToday(await getJson<Today | null>(TODAY_KEY, null));
        return;
      }
      throw error;
    }
  }, [api]);

  const send = useCallback(
    async (event: ClockEvent, offline: boolean) => {
      const form = new FormData();
      for (const [name, value] of Object.entries(clockFields(event, offline))) form.append(name, value);
      if (event.photo) {
        // React Native's FormData sends a file given its uri, name and type.
        form.append('photo', event.photo as unknown as Blob);
      }
      await api('POST', '/attendance/clock', { form });
    },
    [api],
  );

  const sync = useCallback(async () => {
    if (syncing.current || !ready) return;
    const waiting = await getJson<ClockEvent[]>(keys.queue, []);
    if (!waiting.length) return;
    syncing.current = true;
    try {
      const result = await flushQueue(waiting, (event) => send(event, true));
      await saveQueue(result.remaining);
      if (result.rejected.length) setRejected((r) => [...r, ...result.rejected]);
      if (result.sent.length || result.rejected.length) await refresh().catch(() => undefined);
    } finally {
      syncing.current = false;
    }
  }, [ready, send, saveQueue, refresh]);

  const clock = useCallback(
    async (action: 'in' | 'out', photo?: QueuedPhoto) => {
      const position = await currentPosition();
      const event: ClockEvent = {
        id: randomUUID(),
        action,
        recordedAt: new Date().toISOString(),
        ...(position ?? {}),
        ...(photo ? { photo } : {}),
      };
      try {
        await send(event, false);
        await refresh().catch(() => undefined);
        return 'sent';
      } catch (error) {
        if (!(error instanceof OfflineError)) throw error;
        if (!today?.offline.allowed) {
          throw new ApiError(
            0,
            'offline',
            "You're offline, and clocking in without signal isn't switched on. Try again when you have signal.",
          );
        }
        await saveQueue([...(await getJson<ClockEvent[]>(keys.queue, [])), event]);
        return 'kept';
      }
    },
    [send, refresh, today, saveQueue],
  );

  // Load what's waiting and the last known day; then send whenever the phone is back online.
  useEffect(() => {
    if (!ready) return;
    void (async () => {
      setQueue(await getJson<ClockEvent[]>(keys.queue, []));
      await refresh().catch(() => undefined);
      await sync();
    })();
    const network = Network.addNetworkStateListener((state) => {
      if (state.isConnected && state.isInternetReachable !== false) void sync();
    });
    const appState = AppState.addEventListener('change', (state) => {
      if (state === 'active') void sync();
    });
    return () => {
      network.remove();
      appState.remove();
    };
  }, [ready, refresh, sync]);

  const value = useMemo<ClockState>(
    () => ({
      today,
      clockedIn: clockedInAfter(today?.clocked_in ?? false, queue),
      queue,
      rejected,
      refresh,
      clock,
      sync,
      dismissRejected: () => setRejected([]),
    }),
    [today, queue, rejected, refresh, clock, sync],
  );

  return <ClockContext.Provider value={value}>{children}</ClockContext.Provider>;
}
