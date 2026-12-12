import { useEffect, useState } from 'react';
import { Loader2, Pause, Play } from 'lucide-react';
import { ensureMediaToken } from '../api';
import { getFileStreamUrl } from '../api/files';
import { notify } from '../lib/notify';

/**
 * One <audio> for the whole page: starting a theme stops the one playing,
 * and every button knows whether it is the one that plays.
 */
const audio: { el: HTMLAudioElement | null; src: string | null } = { el: null, src: null };
const listeners = new Set<() => void>();
const changed = () => listeners.forEach(fn => fn());

function player(): HTMLAudioElement {
  if (!audio.el) {
    audio.el = new Audio();
    ['play', 'pause', 'ended', 'waiting', 'playing', 'error'].forEach(e => audio.el!.addEventListener(e, changed));
    audio.el.addEventListener('error', () => {
      if (audio.src) notify({ type: 'error', title: "Couldn't play the theme", message: 'theme.mp3 is gone or unreadable' });
      audio.src = null;
      changed();
    });
  }
  return audio.el;
}

/** Stop whatever theme is playing (for tests and for leaving the page). */
export function stopThemePlayback() {
  if (audio.el) audio.el.pause();
  audio.src = null;
  changed();
}

/** Play / pause a movie folder's theme.mp3, through the explorer's stream route. */
export function ThemePlayButton({ movieDir, version, title }: { movieDir: string; version?: number | string; title: string }) {
  const key = `${movieDir}#${version ?? ''}`;
  const [, rerender] = useState(0);
  useEffect(() => {
    const fn = () => rerender(n => n + 1);
    listeners.add(fn);
    return () => { listeners.delete(fn); };
  }, []);
  // Leaving the page (unmounting the last button) stops the music
  useEffect(() => () => { if (audio.src === key) stopThemePlayback(); }, [key]);

  const mine = audio.src === key;
  const playing = mine && !!audio.el && !audio.el.paused;
  const loading = mine && !!audio.el && !audio.el.paused && audio.el.readyState < 3;

  const toggle = async () => {
    const el = player();
    if (mine) {
      if (el.paused) void el.play().catch(() => undefined);
      else el.pause();
      return;
    }
    await ensureMediaToken();
    el.pause();
    audio.src = key;
    // `v` busts the browser cache when a theme is replaced
    el.src = `${getFileStreamUrl(`${movieDir}/theme.mp3`)}&v=${encodeURIComponent(String(version ?? ''))}`;
    changed();
    void el.play().catch(() => undefined);
  };

  return (
    <button onClick={toggle} title={playing ? 'Pause' : 'Play the theme'}
            aria-label={`${playing ? 'Pause' : 'Play'} the theme of ${title}`} aria-pressed={playing}
            className={`p-1.5 rounded-lg hover:bg-slate-600 ${playing ? 'text-violet-300' : 'text-slate-400 hover:text-white'}`}>
      {loading ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
        : playing ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
    </button>
  );
}
