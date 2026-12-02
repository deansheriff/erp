/** Opening an attachment: download it with the sign-in token, then hand it to the phone
 * (preview, share or open in another app). */

import { File, Paths } from 'expo-file-system';
import * as Sharing from 'expo-sharing';
import { Platform } from 'react-native';

export async function openAttachment(server: string, token: string, url: string, name: string): Promise<void> {
  const absolute = url.startsWith('http') ? url : `${server}${url}`;
  if (Platform.OS === 'web') {
    globalThis.open?.(absolute, '_blank');
    return;
  }
  const safe = name.replace(/[^\w.\- ]+/g, '_').slice(-120) || 'attachment';
  const destination = new File(Paths.cache, `${Date.now()}-${safe}`);
  const file = await File.downloadFileAsync(absolute, destination, { headers: { Authorization: `Bearer ${token}` } });
  if (await Sharing.isAvailableAsync()) await Sharing.shareAsync(file.uri);
}
