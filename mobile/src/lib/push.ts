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
      // HIGH: a pop-up over other apps as well as the sound, as on the web. Android fixes a
      // channel's importance once it's created, so this only applies to new installs.
      importance: Notifications.AndroidImportance.HIGH,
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
  const path = link.split('?')[0];
  if (/^\/(leave|expenses|projects)\/approvals/.test(path) || path === '/attendance/team') return '/approvals';
  if (path.startsWith('/approvals')) return '/approvals';
  if (path.startsWith('/announcements/')) return path;
  if (path.startsWith('/announcements')) return '/announcements';
  if (path.startsWith('/attendance')) return '/attendance';
  if (path.startsWith('/leave')) return '/leave';
  if (/^\/expenses\/[0-9a-f-]{36}$/.test(path)) return path;
  if (path.startsWith('/expenses')) return '/expenses';
  if (path.startsWith('/payslips')) return '/payslips';
  if (/^\/chat\/[0-9a-f-]{36}$/.test(path)) return path;
  if (path.startsWith('/chat')) return '/chat';
  if (path === '/conversations') {
    const chat = /[?&]c=([0-9a-f-]{36})(&|$)/.exec(link);
    return chat ? `/customers/${chat[1]}` : '/chat';
  }
  if (path.startsWith('/assistant')) return '/assistant';
  const task = /^\/agents\/tasks\/([0-9a-f-]{36})$/.exec(path);
  if (task) return `/tasks/${task[1]}`;
  if (path.startsWith('/agents')) return '/tasks';
  return '/inbox';
}
