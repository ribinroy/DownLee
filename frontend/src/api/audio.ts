import { authFetch } from './index';
import type { AudioFormat, AudioQuality } from '../utils/audio';

// Audio-only downloads (backend/audio.py): Settings -> Audio.

export interface AudioSettings {
  /** The music folder in force. */
  folder: string;
  is_default: boolean;
  default_folder: string;
  /** Why nothing can be saved there, or null. */
  problem: string | null;
  format: AudioFormat;
  quality: AudioQuality;
}

export interface AudioSettingsChanges {
  /** null goes back to the default folder. */
  folder?: string | null;
  format?: AudioFormat;
  quality?: AudioQuality;
}

async function call(init: RequestInit = {}): Promise<AudioSettings> {
  const res = await authFetch('/api/settings/audio', init);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((data as { error?: string }).error || `Request failed (${res.status})`);
  return data as AudioSettings;
}

export const fetchAudioSettings = () => call();

export const saveAudioSettings = (changes: AudioSettingsChanges) => call({
  method: 'PUT',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(changes),
});
