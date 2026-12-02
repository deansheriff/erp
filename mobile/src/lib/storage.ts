/** Where the app keeps things on the phone. The sign-in token goes in the secure store
 * (Keychain / Keystore); the server address, preferences and the offline clock queue are
 * not secret and go in AsyncStorage. In a browser preview both fall back to localStorage. */

import AsyncStorage from '@react-native-async-storage/async-storage';
import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';

const web = Platform.OS === 'web';

export const keys = {
  token: 'kx.token',
  server: 'kx.server',
  organisation: 'kx.organisation',
  biometric: 'kx.biometric',
  queue: 'kx.clockQueue',
} as const;

export async function getSecret(key: string): Promise<string | null> {
  if (web) return globalThis.localStorage?.getItem(key) ?? null;
  return SecureStore.getItemAsync(key);
}

export async function setSecret(key: string, value: string | null): Promise<void> {
  if (web) {
    if (value === null) globalThis.localStorage?.removeItem(key);
    else globalThis.localStorage?.setItem(key, value);
    return;
  }
  if (value === null) await SecureStore.deleteItemAsync(key);
  else await SecureStore.setItemAsync(key, value);
}

export async function getValue(key: string): Promise<string | null> {
  return AsyncStorage.getItem(key);
}

export async function setValue(key: string, value: string | null): Promise<void> {
  if (value === null) await AsyncStorage.removeItem(key);
  else await AsyncStorage.setItem(key, value);
}

export async function getJson<T>(key: string, fallback: T): Promise<T> {
  const raw = await AsyncStorage.getItem(key);
  if (!raw) return fallback;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

export async function setJson(key: string, value: unknown): Promise<void> {
  await AsyncStorage.setItem(key, JSON.stringify(value));
}
