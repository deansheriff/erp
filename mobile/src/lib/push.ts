/** Push notifications through Expo (ADR 0036). The phone's Expo push token is sent to the
 * server, which pushes "who and what" (never a message's text) to it. Getting a token needs
 * the EAS project id, set once the app is linked to an Expo account (`eas init`). */

import Constants from 'expo-constants';
import * as Device from 'expo-device';
import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';

import { request, type Client } from './api';

Notifications.setNotificationHandler({
  handleNotification: async () => ({
    shouldShowBanner: true,
    shouldShowList: true,
    shouldPlaySound: true,
    shouldSetBadge: true,
  }),
});

function projectId(): string | undefined {
  const extra = Constants.expoConfig?.extra as { eas?: { projectId?: string } } | undefined;
  return extra?.eas?.projectId ?? Constants.easConfig?.projectId;
}

/** Ask for permission, then send this phone's push token. Quietly does nothing on a
 * simulator, in a browser, or before the app is linked to an Expo project. */
export async function registerForPush(client: Client): Promise<void> {
  if (Platform.OS === 'web' || !Device.isDevice) return;
  const id = projectId();
  if (!id) return;
  if (Platform.OS === 'android') {
    await Notifications.setNotificationChannelAsync('default', {
      name: 'Notifications',
      importance: Notifications.AndroidImportance.DEFAULT,
    });
  }
  const current = await Notifications.getPermissionsAsync();
  const status = current.granted ? current : await Notifications.requestPermissionsAsync();
  if (!status.granted) return;
  try {
    const { data } = await Notifications.getExpoPushTokenAsync({ projectId: id });
    await request(client, 'PUT', '/me/push-token', { json: { token: data } });
  } catch {
    // Offline or Expo unreachable: the next sign-in or app start tries again.
  }
}

export async function unregisterPush(client: Client): Promise<void> {
  if (Platform.OS === 'web') return;
  await request(client, 'PUT', '/me/push-token', { json: { token: null } });
}

/** Where a tapped notification leads in the app, from the server's web link. */
export function appPathFor(link: string | null | undefined): string | null {
  if (!link) return null;
  if (link.startsWith('/announcements/')) return link.split('?')[0];
  if (link.startsWith('/announcements')) return '/announcements';
  if (link.startsWith('/attendance')) return '/attendance';
  if (link.startsWith('/approvals')) return '/approvals';
  return '/inbox';
}
