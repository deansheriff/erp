/**
 * Who is signed in, to which server. The phone stays signed in on a device session (ADR
 * 0036) until the person signs out or revokes it under Security; with biometric unlock on,
 * the app asks for a fingerprint or Face ID when it opens.
 */

import * as LocalAuthentication from 'expo-local-authentication';
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { AppState, Platform } from 'react-native';

import { ApiError, OfflineError, request, type Body } from './api';
import { registerForPush, unregisterPush } from './push';
import { normaliseServer } from './server';
import { getSecret, getValue, keys, setSecret, setValue } from './storage';

/** Back from the background after this long, the app asks to unlock again. */
const RELOCK_AFTER_MS = 60_000;

export type Me = { id: string; full_name: string; email: string };

export type Stage = 'loading' | 'no-server' | 'signed-out' | 'two-step' | 'signed-in';

type Session = {
  stage: Stage;
  server: string | null;
  /** The device session token, for downloads that can't go through `api`. */
  token: string | null;
  organisation: string | null;
  me: Me | null;
  locked: boolean;
  biometric: boolean;
  api: <T>(method: 'GET' | 'POST' | 'PUT' | 'DELETE', path: string, body?: Body, timeoutMs?: number) => Promise<T>;
  chooseServer: (address: string) => Promise<string | null>;
  forgetServer: () => Promise<void>;
  signIn: (email: string, password: string) => Promise<void>;
  verifyTwoStep: (code: string, recovery: boolean) => Promise<void>;
  signOut: () => Promise<void>;
  unlock: () => Promise<boolean>;
  setBiometric: (on: boolean) => Promise<void>;
};

const SessionContext = createContext<Session | null>(null);

export function useSession(): Session {
  const value = useContext(SessionContext);
  if (!value) throw new Error('useSession outside SessionProvider');
  return value;
}

function deviceName(): string {
  if (Platform.OS === 'ios') return 'iPhone';
  if (Platform.OS === 'android') return 'Android phone';
  return 'Browser';
}

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [stage, setStage] = useState<Stage>('loading');
  const [server, setServer] = useState<string | null>(null);
  const [organisation, setOrganisation] = useState<string | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [locked, setLocked] = useState(false);
  const [biometric, setBiometricState] = useState(false);
  const backgroundSince = useRef<number | null>(null);

  const clear = useCallback(async () => {
    await setSecret(keys.token, null);
    setToken(null);
    setMe(null);
    setLocked(false);
    setStage('signed-out');
  }, []);

  const api = useCallback(
    <T,>(method: 'GET' | 'POST' | 'PUT' | 'DELETE', path: string, body?: Body, timeoutMs?: number) => {
      if (!server) return Promise.reject(new OfflineError());
      return request<T>({ server, token, onUnauthorised: () => void clear() }, method, path, body, timeoutMs);
    },
    [server, token, clear],
  );

  // Start: the saved server and token, then who that token belongs to.
  useEffect(() => {
    (async () => {
      const savedServer = await getValue(keys.server);
      setOrganisation(await getValue(keys.organisation));
      const useBiometric = (await getValue(keys.biometric)) === 'on';
      setBiometricState(useBiometric);
      if (!savedServer) {
        setStage('no-server');
        return;
      }
      setServer(savedServer);
      const savedToken = await getSecret(keys.token);
      if (!savedToken) {
        setStage('signed-out');
        return;
      }
      setToken(savedToken);
      try {
        setMe(await request<Me>({ server: savedServer, token: savedToken }, 'GET', '/me'));
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          await setSecret(keys.token, null);
          setToken(null);
          setStage('signed-out');
          return;
        }
        // Offline: stay signed in, so clocking in can still be kept on the phone.
      }
      setLocked(useBiometric);
      setStage('signed-in');
    })();
  }, []);

  // Ask to unlock again after a while in the background.
  useEffect(() => {
    const subscription = AppState.addEventListener('change', (state) => {
      if (state === 'background') backgroundSince.current = Date.now();
      if (state === 'active' && backgroundSince.current !== null) {
        const away = Date.now() - backgroundSince.current;
        backgroundSince.current = null;
        if (biometric && token && away > RELOCK_AFTER_MS) setLocked(true);
      }
    });
    return () => subscription.remove();
  }, [biometric, token]);

  const chooseServer = useCallback(async (address: string) => {
    const origin = normaliseServer(address);
    if (!origin) return "That doesn't look like an address. Try something like erp.yourcompany.com.";
    try {
      const org = await request<{ name: string }>({ server: origin, token: null }, 'GET', '/organisation');
      await setValue(keys.server, origin);
      await setValue(keys.organisation, org.name);
      setServer(origin);
      setOrganisation(org.name);
      setStage('signed-out');
      return null;
    } catch (error) {
      if (error instanceof OfflineError) {
        return "We couldn't reach that address. Check it, and your connection.";
      }
      return "That address isn't a Kxmeleon server.";
    }
  }, []);

  const forgetServer = useCallback(async () => {
    await setValue(keys.server, null);
    await setValue(keys.organisation, null);
    await setSecret(keys.token, null);
    setServer(null);
    setOrganisation(null);
    setToken(null);
    setStage('no-server');
  }, []);

  const afterSignIn = useCallback(async (origin: string, newToken: string) => {
    const who = await request<Me>({ server: origin, token: newToken }, 'GET', '/me');
    setMe(who);
    setLocked(false);
    setStage('signed-in');
    void registerForPush({ server: origin, token: newToken });
  }, []);

  const signIn = useCallback(
    async (email: string, password: string) => {
      if (!server) return;
      const result = await request<{ status: string; token: string }>(
        { server, token: null },
        'POST',
        '/auth/sign-in',
        { json: { email, password, device_name: deviceName() } },
      );
      await setSecret(keys.token, result.token);
      setToken(result.token);
      if (result.status === 'two_step_required') setStage('two-step');
      else await afterSignIn(server, result.token);
    },
    [server, afterSignIn],
  );

  const verifyTwoStep = useCallback(
    async (code: string, recovery: boolean) => {
      if (!server || !token) return;
      await request({ server, token }, 'POST', '/auth/two-step', { json: { code, recovery } });
      await afterSignIn(server, token);
    },
    [server, token, afterSignIn],
  );

  const signOut = useCallback(async () => {
    if (server && token) {
      const client = { server, token };
      await unregisterPush(client).catch(() => undefined);
      await request(client, 'POST', '/auth/sign-out').catch(() => undefined);
    }
    await clear();
  }, [server, token, clear]);

  const unlock = useCallback(async () => {
    const result = await LocalAuthentication.authenticateAsync({
      promptMessage: `Unlock ${organisation ?? 'Kxmeleon'}`,
    });
    if (result.success) setLocked(false);
    return result.success;
  }, [organisation]);

  const setBiometric = useCallback(async (on: boolean) => {
    await setValue(keys.biometric, on ? 'on' : null);
    setBiometricState(on);
  }, []);

  const value = useMemo<Session>(
    () => ({
      stage,
      server,
      token,
      organisation,
      me,
      locked,
      biometric,
      api,
      chooseServer,
      forgetServer,
      signIn,
      verifyTwoStep,
      signOut,
      unlock,
      setBiometric,
    }),
    [
      stage,
      server,
      token,
      organisation,
      me,
      locked,
      biometric,
      api,
      chooseServer,
      forgetServer,
      signIn,
      verifyTwoStep,
      signOut,
      unlock,
      setBiometric,
    ],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
