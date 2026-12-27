import type { Download } from '../types';

export type AudioFormat = 'mp3' | 'm4a';
export type AudioQuality = 'best' | '320' | '256' | '192' | '128';

export const AUDIO_FORMATS: AudioFormat[] = ['mp3', 'm4a'];
export const AUDIO_QUALITIES: AudioQuality[] = ['best', '320', '256', '192', '128'];

export const qualityLabel = (quality: AudioQuality) => (quality === 'best' ? 'Best' : `${quality} kbps`);

/** An audio download past 99%: its bytes are in, ffmpeg is making the file. */
export const isConverting = (d: Pick<Download, 'audio' | 'status' | 'progress'>) =>
  !!d.audio && d.status === 'downloading' && (d.progress || 0) >= 99;
