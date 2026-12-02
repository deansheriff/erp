/** A date chosen with the phone's own date picker (a plain field in a browser preview). */

import DateTimePicker from '@react-native-community/datetimepicker';
import { useState } from 'react';
import { Platform, Pressable, Text, TextInput, View } from 'react-native';

import { shortDay } from '../lib/format';
import { colors } from '../lib/theme';
import { Icon, styles } from './ui';

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

export function DateField({
  label,
  value,
  onChange,
  minimum,
  maximum,
  error,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  minimum?: string;
  maximum?: string;
  error?: string;
}) {
  const [open, setOpen] = useState(false);
  const toDate = (s?: string) => (s ? new Date(`${s}T12:00:00`) : undefined);

  return (
    <View style={{ gap: 6 }}>
      <Text style={styles.fieldLabel}>{label}</Text>
      {Platform.OS === 'web' ? (
        <TextInput value={value} onChangeText={onChange} placeholder="YYYY-MM-DD" style={styles.input} accessibilityLabel={label} />
      ) : (
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={`${label}: ${value ? shortDay(value) : 'not chosen'}`}
          onPress={() => setOpen(true)}
          style={[styles.input, { flexDirection: 'row', alignItems: 'center', gap: 10 }, error ? { borderColor: colors.destructive } : null]}
        >
          <Icon name="calendar-today" size={20} color={colors.iris} />
          <Text style={[styles.body, { flex: 1, color: value ? colors.ink : colors.ink3 }]}>{value ? shortDay(value) : 'Choose a date'}</Text>
        </Pressable>
      )}
      {open ? (
        <DateTimePicker
          value={toDate(value) ?? new Date()}
          mode="date"
          minimumDate={toDate(minimum)}
          maximumDate={toDate(maximum)}
          onChange={(event, date) => {
            setOpen(Platform.OS === 'ios');
            if (event.type === 'set' && date) onChange(iso(date));
            if (Platform.OS === 'ios' && event.type === 'dismissed') setOpen(false);
          }}
        />
      ) : null}
      {error ? <Text style={styles.error}>{error}</Text> : null}
    </View>
  );
}
