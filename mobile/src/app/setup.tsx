/** First launch: the organisation's address (design: app.server). */

import { useState } from 'react';
import { View } from 'react-native';

import { AuthShell } from '../components/AuthShell';
import { Alert, Button, Field } from '../components/ui';
import { useSession } from '../lib/session';

export default function Setup() {
  const { chooseServer } = useSession();
  const [address, setAddress] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    setBusy(true);
    setError(await chooseServer(address));
    setBusy(false);
  };

  return (
    <AuthShell
      organisation={null}
      title="Connect to your organisation"
      lead="Enter the address you use for Kxmeleon on the web. You only do this once."
      note="Ask your HR team if you're not sure of the address."
    >
      <View style={{ gap: 16 }}>
        <Field
          label="Organisation address"
          placeholder="erp.yourcompany.com"
          value={address}
          onChangeText={setAddress}
          autoCapitalize="none"
          autoCorrect={false}
          keyboardType="url"
          textContentType="URL"
          returnKeyType="go"
          onSubmitEditing={submit}
        />
        {error ? <Alert text={error} /> : null}
        <Button label="Continue" onPress={submit} busy={busy} disabled={!address.trim()} />
      </View>
    </AuthShell>
  );
}
