/** Load something from the API for a screen, with pull-to-refresh and a reload when the
 * screen comes back into view. */

import { useFocusEffect } from 'expo-router';
import { useCallback, useRef, useState } from 'react';

import { messageOf } from './api';
import { useSession } from './session';

export function useApi<T>(path: string | null) {
  const { api } = useSession();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const loaded = useRef(false);

  const load = useCallback(
    async (pull = false) => {
      if (!path) return;
      if (pull) setRefreshing(true);
      try {
        setData(await api<T>('GET', path));
        setError(null);
        loaded.current = true;
      } catch (e) {
        setError(messageOf(e));
      } finally {
        setRefreshing(false);
      }
    },
    [api, path],
  );

  useFocusEffect(
    useCallback(() => {
      void load();
    }, [load]),
  );

  return { data, error, refreshing, reload: () => load(true), setData, loading: !loaded.current && !error };
}
