import { useCallback, useEffect, useRef, useState } from 'react';
import { bufferedEnd, CONTROLS_IDLE_MS } from '../utils/player';

const EVENTS = [
  'play', 'pause', 'timeupdate', 'seeking', 'seeked', 'loadedmetadata', 'durationchange', 'progress',
  'volumechange', 'ratechange', 'ended', 'emptied',
];
// The element has (or has stopped fetching) what it needs. 'suspend' is iOS
// parking a video it wants a tap for - that is a play button, not a spinner.
const SETTLED = ['playing', 'canplay', 'loadeddata', 'seeked', 'suspend', 'pause', 'error'];

const read = (v: HTMLVideoElement) => ({
  playing: !v.paused,
  time: v.currentTime,
  duration: isFinite(v.duration) ? v.duration : 0,
  buffered: v.buffered ? bufferedEnd(v.buffered, v.currentTime) : 0,
  volume: v.volume,
  muted: v.muted,
  rate: v.playbackRate || 1,
});

/** What the controls show, mirrored from the shared <video> element. */
export function useVideoState(video: HTMLVideoElement) {
  const [state, setState] = useState(() => read(video));
  const [loading, setLoading] = useState(() => video.networkState === 2 && video.readyState < 3);
  const [failed, setFailed] = useState(() => !!video.error);
  useEffect(() => {
    const update = () => setState(read(video));
    const wait = () => setLoading(true);
    const settle = () => setLoading(false);
    const fail = () => setFailed(true);
    const fresh = () => { setFailed(false); setLoading(true); };
    EVENTS.forEach(e => video.addEventListener(e, update));
    SETTLED.forEach(e => video.addEventListener(e, settle));
    video.addEventListener('waiting', wait);
    video.addEventListener('error', fail);
    video.addEventListener('loadstart', fresh);
    return () => {
      EVENTS.forEach(e => video.removeEventListener(e, update));
      SETTLED.forEach(e => video.removeEventListener(e, settle));
      video.removeEventListener('waiting', wait);
      video.removeEventListener('error', fail);
      video.removeEventListener('loadstart', fresh);
    };
  }, [video]);
  return { ...state, loading: loading && !failed, failed };
}

/**
 * Whether the controls are up: always while paused or `pinned` (a menu, a
 * drag, the pointer resting on them), otherwise for a few seconds after `wake`.
 */
export function useIdleControls(video: HTMLVideoElement | null, pinned: boolean) {
  const [awake, setAwake] = useState(true);
  const [playing, setPlaying] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const wake = useCallback(() => {
    setAwake(true);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setAwake(false), CONTROLS_IDLE_MS);
  }, []);

  useEffect(() => {
    if (!video) return;
    const onPlay = () => { setPlaying(true); wake(); };
    const onPause = () => { setPlaying(false); wake(); };
    video.addEventListener('play', onPlay);
    video.addEventListener('pause', onPause);
    return () => {
      video.removeEventListener('play', onPlay);
      video.removeEventListener('pause', onPause);
    };
  }, [video, wake]);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);

  const visible = awake || !playing || pinned;
  /** A single tap on the picture: show them, or put them away. */
  const toggle = () => {
    if (visible && playing && !pinned) {
      if (timer.current) clearTimeout(timer.current);
      setAwake(false);
    } else {
      wake();
    }
  };
  return { visible, wake, toggle };
}
