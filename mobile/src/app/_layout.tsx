/** The app's root: the session, the clock, and which screens are reachable at each step
 * (server address → sign in → two-step → unlock → the app). */

import * as Notifications from 'expo-notifications';
import { router, Stack } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { useEffect } from 'react';
import { Platform } from 'react-native';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { Loading } from '../components/ui';
import { ChatProvider } from '../lib/chat';
import { ClockProvider } from '../lib/clock';
import { appPathFor } from '../lib/push';
import { SessionProvider, useSession } from '../lib/session';
import { colors } from '../lib/theme';

/** A tapped notification opens what it's about (phones only: there are no pushes on the web). */
function NotificationOpener({ ready }: { ready: boolean }) {
  const response = Notifications.useLastNotificationResponse();
  useEffect(() => {
    if (!ready || !response) return;
    const link = response.notification.request.content.data?.link;
    const path = appPathFor(typeof link === 'string' ? link : null);
    if (path) router.push(path as never);
  }, [ready, response]);
  return null;
}

function Routes() {
  const { stage, locked } = useSession();
  const inApp = stage === 'signed-in' && !locked;

  if (stage === 'loading') return <Loading />;
  return (
    <>
    {Platform.OS !== 'web' ? <NotificationOpener ready={inApp} /> : null}
    <Stack
      screenOptions={{
        headerShadowVisible: false,
        headerStyle: { backgroundColor: colors.canvas },
        headerTintColor: colors.ink,
        headerTitleStyle: { fontWeight: '600' },
        contentStyle: { backgroundColor: colors.canvas },
        headerBackButtonDisplayMode: 'minimal',
      }}
    >
      <Stack.Protected guard={stage === 'no-server'}>
        <Stack.Screen name="setup" options={{ headerShown: false }} />
      </Stack.Protected>
      <Stack.Protected guard={stage === 'signed-out'}>
        <Stack.Screen name="sign-in" options={{ headerShown: false }} />
      </Stack.Protected>
      <Stack.Protected guard={stage === 'two-step'}>
        <Stack.Screen name="two-step" options={{ headerShown: false }} />
      </Stack.Protected>
      <Stack.Protected guard={stage === 'signed-in' && locked}>
        <Stack.Screen name="unlock" options={{ headerShown: false }} />
      </Stack.Protected>
      <Stack.Protected guard={inApp}>
        <Stack.Screen name="(tabs)" options={{ headerShown: false }} />
        <Stack.Screen name="clock" options={{ title: 'Clock in', presentation: 'modal' }} />
        <Stack.Screen name="correction" options={{ title: 'Request a correction' }} />
        <Stack.Screen name="team" options={{ title: 'Team today' }} />
        <Stack.Screen name="approvals" options={{ title: 'Approvals' }} />
        <Stack.Screen name="announcements/index" options={{ title: 'Announcements' }} />
        <Stack.Screen name="announcements/[id]" options={{ title: 'Announcement' }} />
        <Stack.Screen name="announcements/new" options={{ title: 'Post an announcement' }} />
        <Stack.Screen name="announcements/acks/[id]" options={{ title: 'Acknowledgements' }} />
        <Stack.Screen name="approval/[kind]/[id]" options={{ title: 'Approval' }} />
        <Stack.Screen name="leave/index" options={{ title: 'Leave' }} />
        <Stack.Screen name="leave/new" options={{ title: 'Request leave' }} />
        <Stack.Screen name="payslips/index" options={{ title: 'Payslips' }} />
        <Stack.Screen name="payslips/[id]" options={{ title: 'Payslip' }} />
        <Stack.Screen name="expenses/index" options={{ title: 'My expenses' }} />
        <Stack.Screen name="expenses/new" options={{ title: 'New claim' }} />
        <Stack.Screen name="expenses/[id]" options={{ title: 'Claim' }} />
        <Stack.Screen name="jobs/index" options={{ title: 'Jobs' }} />
        <Stack.Screen name="jobs/[id]" options={{ title: 'Job' }} />
        <Stack.Screen name="people/index" options={{ title: 'People' }} />
        <Stack.Screen name="people/[id]" options={{ title: 'Colleague' }} />
        <Stack.Screen name="chat/[id]" options={{ title: 'Chat' }} />
        <Stack.Screen name="chat/new" options={{ title: 'New chat' }} />
        <Stack.Screen name="chat/details/[id]" options={{ title: 'Chat details' }} />
        <Stack.Screen name="customers/[id]" options={{ title: 'Customer chat' }} />
        <Stack.Screen name="customers/template/[id]" options={{ title: 'Send a template' }} />
        <Stack.Screen name="customers/details/[id]" options={{ title: 'Customer' }} />
        <Stack.Screen name="assistant" options={{ title: 'Ask about a policy' }} />
        <Stack.Screen name="tasks/index" options={{ title: 'Tasks' }} />
        <Stack.Screen name="tasks/new" options={{ title: 'New task' }} />
        <Stack.Screen name="tasks/[id]" options={{ title: 'Task' }} />
        <Stack.Screen name="me" options={{ title: 'Me' }} />
        <Stack.Screen name="security" options={{ title: 'Security' }} />
        <Stack.Screen name="notification-settings" options={{ title: 'Notifications' }} />
      </Stack.Protected>
    </Stack>
    </>
  );
}

export default function RootLayout() {
  return (
    <SafeAreaProvider>
      <StatusBar style="auto" />
      <SessionProvider>
        <ClockProvider>
          <ChatProvider>
            <Routes />
          </ChatProvider>
        </ClockProvider>
      </SessionProvider>
    </SafeAreaProvider>
  );
}
