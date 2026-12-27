import { useCallback, useEffect, useMemo, useRef, useState, lazy, Suspense, type ReactNode } from 'react';
import { Loader2 } from 'lucide-react';
import { PlayerControls, type PlayerMenuId, type PlayerPage, type GyroControl, type XrControl } from './player/PlayerControls';
import { VideoInfoPanel } from './VideoInfoPanel';
import { useIdleControls } from '../hooks/useVideoState';
import { useSeekPreviews } from '../hooks/useSeekPreviews';
import { useSubtitleTracks, useDownloadProjection, useSaveDownloadProjection } from '../hooks/useMisc';
import { loadVRPlayer, preloadVRPlayer } from '../lib/vrPreload';
import { getSubtitleUrl, type SubtitleSource } from '../api/subtitles';
import {
  detectProjection, fisheyeFov, recallProjection, rememberProjection, type Projection,
} from '../utils/vr';
import { seekTo, setMuted, togglePlay } from '../utils/player';
import { SEEK_STEP } from '../utils/playerGestures';

const VRVideoPlayer = lazy(() => loadVRPlayer().then((m) => ({ default: m.VRVideoPlayer })));

export interface VideoPlayerProps {
  src: string;
  /** Filename (or path); drives the VR projection guess and the remembered pick. */
  name: string;
  /** Where to look for subtitle tracks - and the file the info (i) panel probes. Omit for a video with none to offer. */
  subtitles?: SubtitleSource;
  onError?: () => void;
  autoPlay?: boolean;
  /** Heading over the picture; `detail` is the small line under it. */
  title?: string;
  detail?: string;
  /** Shows a close button. */
  onClose?: () => void;
  /** Extra controls at the top, before the close button (`PLAYER_BUTTON` gives them its look). */
  extraControls?: ReactNode;
  /** Neighbouring files, for a chevron on either side. */
  prev?: PlayerPage | null;
  next?: PlayerPage | null;
}

const OFF = '';

// TextTrack.mode is the browser's switch, written imperatively (the element
// is React state, so the write is kept out of the component body).
const setTrackMode = (t: TextTrack, mode: TextTrackMode) => { t.mode = mode; };

/**
 * One player for every video DownLee shows: the download list, the transfer
 * files modal and the file explorer. A hidden <video> element carries the
 * stream, the subtitle tracks and the playback position, and the three.js
 * renderer draws it - a flat video on a fitted plane, a VR one on a sphere -
 * so every file opens in the same player with the same controls, and a
 * projection switch never reloads or rewinds: the same element and the same
 * TextTrack feed every view. It fills whatever box it is put in, edge to
 * edge, with the controls (`player/PlayerControls`) over the picture.
 */
export function VideoPlayer({ src, name, subtitles, onError, autoPlay = true, title, detail, onClose, extraControls, prev, next }: VideoPlayerProps) {
  const [video, setVideo] = useState<HTMLVideoElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [aspect, setAspect] = useState<number | undefined>();
  const [manual, setManual] = useState<Projection | null>(() => recallProjection(name));
  const [trackId, setTrackId] = useState<string>(OFF);
  // The cue remembers which track it was read for, so a stale line from the
  // previous track is never shown after a switch.
  const [cueFor, setCueFor] = useState<{ track: string; text: string }>({ track: OFF, text: '' });
  const cue = cueFor.track === trackId ? cueFor.text : '';
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const [fullscreen, setFullscreen] = useState(false);
  const [infoOpen, setInfoOpen] = useState(false);
  const [menu, setMenu] = useState<PlayerMenuId | null>(null);
  const [held, setHeld] = useState(false);
  const [xr, setXr] = useState<XrControl | null>(null);
  const [gyro, setGyro] = useState<GyroControl | null>(null);
  // The previews wait for the first frame, so making them never delays it -
  // and a file the browser can't play gets none.
  const [started, setStarted] = useState(false);
  const canFullscreen = typeof document !== 'undefined' && !!document.fullscreenEnabled;

  useEffect(() => { preloadVRPlayer(); }, []);

  const { data: tracks = [] } = useSubtitleTracks(subtitles ?? null);
  // A download's pick lives on the server too (the headset feed reads it);
  // an explorer path only has this browser's memory.
  const downloadId = subtitles && 'downloadId' in subtitles ? subtitles.downloadId : null;
  const serverPick = useDownloadProjection(downloadId);
  const savePick = useSaveDownloadProjection(downloadId);
  const detected = useMemo(() => detectProjection(name, aspect), [name, aspect]);
  const projection: Projection = manual ?? serverPick.data?.projection ?? detected;

  const { visible, wake, toggle } = useIdleControls(video, menu !== null || infoOpen || held);
  const previews = useSeekPreviews(subtitles, started, () => videoRef.current?.currentTime ?? 0);

  // A new file resets the per-file state; done during render (React's
  // "adjusting state when a prop changes") rather than in an effect, so the
  // old file's pick never renders for a frame.
  const fileKey = `${src}\n${name}`;
  const [seenFile, setSeenFile] = useState(fileKey);
  if (seenFile !== fileKey) {
    setSeenFile(fileKey);
    setManual(recallProjection(name));
    setAspect(undefined);
    setTrackId(OFF);
    setInfoOpen(false);
    setMenu(null);
    setStarted(false);
  }

  const pickProjection = (p: Projection) => {
    const next = p === detected ? null : p;
    setManual(next);
    rememberProjection(name, next);
    if (downloadId != null) savePick.mutate(next);
  };

  // Drive the <track> modes from the picker. The chosen track is 'hidden' -
  // still firing cuechange, not painted onto the <video>, which nobody sees -
  // and the cue text goes to the renderer's subtitle plane.
  useEffect(() => {
    if (!video) return;
    const list = video.textTracks;
    let chosen: TextTrack | null = null;
    for (let i = 0; i < list.length; i++) {
      const t = list[i];
      const mine = t.id === `sub-${trackId}` && trackId !== OFF;
      setTrackMode(t, mine ? 'hidden' : 'disabled');
      if (mine) chosen = t;
    }
    if (!chosen) return;
    const track = chosen;
    const read = () => {
      const cues = track.activeCues;
      const parts: string[] = [];
      for (let i = 0; cues && i < cues.length; i++) {
        const c = cues[i] as VTTCue;
        parts.push(typeof c.getCueAsHTML === 'function' ? (c.getCueAsHTML().textContent ?? '') : c.text);
      }
      setCueFor({ track: trackId, text: parts.join('\n') });
    };
    track.addEventListener('cuechange', read);
    return () => track.removeEventListener('cuechange', read);
  }, [video, trackId, tracks]);

  // Fullscreen takes the whole player, controls and menus included, and the
  // canvas resizes with the box. Not offered where the browser has no element
  // fullscreen (an iPhone); there the player already fills the page.
  useEffect(() => {
    const onChange = () => setFullscreen(!!wrapRef.current && document.fullscreenElement === wrapRef.current);
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, []);

  const toggleFullscreen = () => {
    const el = wrapRef.current;
    if (!el) return;
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
    else void el.requestFullscreen().catch(() => {});
  };

  // The keys work wherever the focus is, except where a key already means
  // something: a form field, or Space on a button that has the focus.
  useEffect(() => {
    if (!video) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const t = e.target instanceof Element ? e.target : null;
      if (t?.closest('input, select, textarea')) return;
      if (e.key === ' ' && t?.closest('button')) return;
      const act = ({
        ' ': () => togglePlay(video),
        k: () => togglePlay(video),
        m: () => setMuted(video, !video.muted),
        f: canFullscreen ? toggleFullscreen : undefined,
        arrowleft: () => seekTo(video, video.currentTime - SEEK_STEP),
        arrowright: () => seekTo(video, video.currentTime + SEEK_STEP),
      } as Record<string, (() => void) | undefined>)[e.key.toLowerCase()];
      if (!act) return;
      e.preventDefault();
      act();
      wake();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const closeInfo = useCallback(() => { setInfoOpen(false); wake(); }, [wake]);

  const setVideoEl = useCallback((el: HTMLVideoElement | null) => {
    videoRef.current = el;
    setVideo(el);
  }, []);

  return (
    <div
      ref={wrapRef}
      data-testid="player"
      className={`relative w-full h-full overflow-hidden bg-black select-none ${visible ? '' : 'cursor-none [&_*]:cursor-none'}`}
      onPointerMove={e => { if (e.pointerType !== 'touch') wake(); }}
      onFocus={wake}
    >
      <video
        ref={setVideoEl}
        src={src}
        autoPlay={autoPlay}
        playsInline
        className="hidden"
        controlsList="nodownload"
        crossOrigin="anonymous"
        onError={onError}
        onLoadedData={() => setStarted(true)}
        onLoadedMetadata={e => {
          const v = e.currentTarget;
          if (v.videoWidth && v.videoHeight) setAspect(v.videoWidth / v.videoHeight);
        }}
      >
        {subtitles && tracks.map(t => (
          <track
            key={t.id}
            id={`sub-${t.id}`}
            kind="subtitles"
            src={getSubtitleUrl(subtitles, t.id)}
            srcLang={t.lang ?? undefined}
            label={t.label}
          />
        ))}
        Your browser does not support the video tag.
      </video>

      {video && (
        <>
          <Suspense
            fallback={
              <div className="absolute inset-0 flex items-center justify-center text-slate-400" role="status" aria-label="Loading player">
                <Loader2 className="w-8 h-8 animate-spin motion-reduce:animate-none" />
              </div>
            }
          >
            <VRVideoPlayer
              video={video} projection={projection} fisheyeFov={fisheyeFov(name)} subtitle={cue}
              raiseSubtitle={visible} onTap={toggle} onXr={setXr} onGyro={setGyro}
            />
          </Suspense>
          <PlayerControls
            video={video} visible={visible} onWake={wake} onHold={setHeld}
            title={title} detail={detail} onClose={onClose} extraControls={extraControls} prev={prev} next={next}
            menu={menu} onMenu={setMenu}
            tracks={tracks} trackId={trackId} onTrack={setTrackId}
            projection={projection} detected={detected} onProjection={pickProjection}
            onInfo={subtitles ? () => setInfoOpen(true) : undefined}
            xr={xr} gyro={gyro} fullscreen={fullscreen} onToggleFullscreen={canFullscreen ? toggleFullscreen : undefined}
            aspect={aspect} previews={previews}
          />
        </>
      )}

      {infoOpen && subtitles && (
        <VideoInfoPanel source={subtitles} name={name} onClose={closeInfo} />
      )}
    </div>
  );
}
