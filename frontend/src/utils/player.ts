// Decisions behind the player's controls, kept pure so they can be tested
// without a video or a layout.
import { splitProjection, type Projection, type Stereo } from './vr';
import type { SubtitleTrack } from '../api/subtitles';

/** How long the controls stay up after the last sign of life while playing. */
export const CONTROLS_IDLE_MS = 3000;
export const PLAYBACK_RATES = [0.5, 0.75, 1, 1.25, 1.5, 2];

// Imperative <video> writes live here: the element arrives as a prop or
// state, and the React compiler's lint treats a write to one as a mutation.
export const seekTo = (v: HTMLVideoElement, t: number) => {
  const end = isFinite(v.duration) ? v.duration : 0;
  v.currentTime = Math.min(Math.max(0, t), end);
};
export const setMuted = (v: HTMLVideoElement, muted: boolean) => { v.muted = muted; };
export const setRate = (v: HTMLVideoElement, rate: number) => { v.playbackRate = rate; };
export const setVolume = (v: HTMLVideoElement, volume: number) => {
  v.volume = volume;
  // Raising the volume is "I want to hear it", mute or not.
  if (volume > 0 && v.muted) v.muted = false;
};
export const togglePlay = (v: HTMLVideoElement) => {
  if (v.paused) void v.play().catch(() => {});
  else v.pause();
};

/** iOS ignores `volume` writes (the hardware buttons own it): no slider there. */
export function canSetVolume(): boolean {
  const probe = document.createElement('video');
  probe.volume = 0.5;
  return probe.volume === 0.5;
}

/** The speeds to offer, with an odd one the element already has slotted in. */
export const rateOptions = (rate: number) =>
  PLAYBACK_RATES.includes(rate) ? PLAYBACK_RATES : [...PLAYBACK_RATES, rate].sort((a, b) => a - b);

/** End of the buffered stretch the playhead is in (what will play without a stall). */
export function bufferedEnd(ranges: Pick<TimeRanges, 'length' | 'start' | 'end'>, time: number): number {
  for (let i = 0; i < ranges.length; i++) {
    if (time >= ranges.start(i) - 0.5 && time <= ranges.end(i)) return ranges.end(i);
  }
  return 0;
}

// ---- Badges: the current choice in a few characters under the icon ----

const LAYOUT_BADGE = { flat: 'Flat', '180': '180', '360': '360', fisheye: 'Fish' } as const;

export function projectionBadge(p: Projection): string {
  const { layout, stereo } = splitProjection(p);
  if (stereo === 'mono') return layout === 'fisheye' ? 'Fisheye' : LAYOUT_BADGE[layout];
  return `${LAYOUT_BADGE[layout]} ${stereo.toUpperCase()}`;
}

// Containers tag languages with three letters, sidecars mostly with two.
const LANG3: Record<string, string> = {
  eng: 'EN', ger: 'DE', deu: 'DE', fre: 'FR', fra: 'FR', spa: 'ES', ita: 'IT', por: 'PT', dut: 'NL', nld: 'NL',
  rus: 'RU', jpn: 'JA', chi: 'ZH', zho: 'ZH', kor: 'KO', ara: 'AR', hin: 'HI', mal: 'ML', tam: 'TA', swe: 'SV',
  pol: 'PL', tur: 'TR',
};

export function subtitleBadge(track: Pick<SubtitleTrack, 'lang'> | null | undefined): string {
  if (!track) return 'Off';
  const lang = track.lang?.toLowerCase();
  return lang ? LANG3[lang] ?? lang.slice(0, 3).toUpperCase() : 'On';
}

// ---- Seek preview ----

export interface PreviewFrame { at: number; url: string }

/**
 * The picture to show for a point of the video: the nearest one, unless that
 * is more than a whole interval away - then the right one isn't made yet, and
 * a scene from elsewhere would mislead more than the bare time does.
 */
export function nearestFrame(frames: PreviewFrame[], time: number, interval: number): PreviewFrame | null {
  let best: PreviewFrame | null = null;
  for (const f of frames) if (!best || Math.abs(f.at - time) < Math.abs(best.at - time)) best = f;
  return best && Math.abs(best.at - time) <= interval ? best : null;
}

const PREVIEW_W = 192;
const PREVIEW_H = 128;

/** Size of the preview picture: one eye of the frame, fitted into 192 x 128. */
export function previewSize(videoAspect: number | undefined, stereo: Stereo): { width: number; height: number } {
  let aspect = videoAspect && videoAspect > 0 ? videoAspect : 16 / 9;
  if (stereo === 'sbs') aspect /= 2;
  if (stereo === 'tb') aspect *= 2;
  return aspect > PREVIEW_W / PREVIEW_H
    ? { width: PREVIEW_W, height: Math.round(PREVIEW_W / aspect) }
    : { width: Math.round(PREVIEW_H * aspect), height: PREVIEW_H };
}

/** Centre of the bubble over the bar: above the pointer, kept inside the bar's ends. */
export function clampBubble(x: number, bubble: number, bar: number): number {
  const half = bubble / 2;
  return bar <= bubble ? bar / 2 : Math.min(Math.max(x, half), bar - half);
}

// ---- Focus ----

const FOCUSABLE = 'button:not([disabled]), a[href], input:not([disabled]), select, textarea, [tabindex="0"]';

/** Keep Tab inside `box` (a modal layer): past either end it wraps around. */
export function trapTab(e: { key: string; shiftKey: boolean; preventDefault: () => void }, box: HTMLElement | null) {
  if (e.key !== 'Tab' || !box) return;
  const items = Array.from(box.querySelectorAll<HTMLElement>(FOCUSABLE));
  const first = items[0];
  const last = items[items.length - 1];
  if (!first) { e.preventDefault(); return; }
  const active = document.activeElement;
  const outside = !active || !box.contains(active);
  if (e.shiftKey ? outside || active === box || active === first : outside || active === last) {
    e.preventDefault();
    (e.shiftKey ? last : first).focus();
  }
}

/** A control button: 44px, the smallest comfortable touch target. */
export const PLAYER_BUTTON =
  'w-11 h-11 shrink-0 flex items-center justify-center rounded-lg text-white transition-colors motion-reduce:transition-none ' +
  'hover:text-cyan-300 hover:bg-white/10 focus-visible:outline-2 focus-visible:outline-cyan-400';
