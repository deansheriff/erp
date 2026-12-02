/** Sign in with the same email and password as the web (design: app.sign_in). */

import * as Linking from 'expo-linking';
import { useState } from 'react';
import { Pressable, Text, View } from 'react-native';

import { AuthShell } from '../components/AuthShell';
import { Alert, Button, Field, Icon, styles } from '../components/ui';
import { messageOf } from '../lib/api';
import { useSession } from '../lib/session';
import { colors } from '../lib/theme';

export default function SignIn() {
  const { organisation, server, signIn, forgetServer } = useSession();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [show, setShow] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    if (!email.includes('@')) {
      setError('Enter your work email address.');
      return;
    }
    if (!password) {
      setError('Enter your password.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await signIn(email.trim(), password);
    } catch (e) {
      setError(messageOf(e));
      setBusy(false);
    }
  };

  return (
    <AuthShell
      organisation={organisation}
      title="Sign in"
      lead="Welcome back. Enter your work credentials."
      note="Your phone stays signed in until you sign out or remove it under Security."
    >
      <View style={{ gap: 16 }}>
        <Field
          label="Work email"
          value={email}
          onChangeText={setEmail}
          autoCapitalize="none"
          autoComplete="email"
          keyboardType="email-address"
          textContentType="username"
        />
        <View>
          <Field
            label="Password"
            value={password}
            onChangeText={setPassword}
            secureTextEntry={!show}
            autoComplete="current-password"
            textContentType="password"
            returnKeyType="go"
            onSubmitEditing={submit}
          />
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={show ? 'Hide password' : 'Show password'}
            onPress={() => setShow(!show)}
            style={{ position: 'absolute', right: 0, bottom: 0, width: 44, height: 44, alignItems: 'center', justifyContent: 'center' }}
          >
            <Icon name={show ? 'visibility-off' : 'visibility'} size={20} color={colors.ink3} />
          </Pressable>
        </View>
        {error ? <Alert text={error} /> : null}
        <Button label="Sign in" onPress={submit} busy={busy} />
      </View>
      <View style={{ alignItems: 'center', gap: 4 }}>
        <Pressable
          accessibilityRole="link"
          onPress={() => server && Linking.openURL(`${server}/forgot-password`)}
          style={{ minHeight: 44, justifyContent: 'center' }}
        >
          <Text style={[styles.label, { color: colors.iris }]}>Forgot your password?</Text>
        </Pressable>
        <Pressable accessibilityRole="button" onPress={forgetServer} style={{ minHeight: 36, justifyContent: 'center' }}>
          <Text style={styles.muted}>Not {organisation ?? 'your organisation'}? Change address</Text>
        </Pressable>
      </View>
    </AuthShell>
  );
}
