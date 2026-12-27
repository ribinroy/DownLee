import { useRef, useState, type ReactNode } from 'react';
import {
  Captions, ChevronLeft, ChevronRight, Gauge, Glasses, Globe, Info, Loader2, Maximize, Minimize, Pause, Play,
  Rotate3d, RotateCcw, RotateCw, Volume1, Volume2, VolumeX, X,
} from 'lucide-react';
import { SeekBar } from './SeekBar';
import { PlayerMenu, type MenuOption } from './PlayerMenu';
import { useVideoState } from '../../hooks/useVideoState';
import {
  PLAYER_BUTTON, canSetVolume, projectionBadge, rateOptions, seekTo, setMuted, setRate, setVolume, subtitleBadge, togglePlay,
  type PreviewFrame,
} from '../../utils/player';
import { SEEK_STEP } from '../../utils/playerGestures';
import { formatClock } from '../../utils/mediaInfo';
import { PROJECTIONS, splitProjection, type Projection } from '../../utils/vr';
import type { SubtitleTrack } from '../../api/subtitles';

export type PlayerMenuId = 'speed' | 'subtitles' | 'view';
export interface PlayerPage { title: string; onClick: () => void }
/** The renderer's headset session: only there when the browser has one to offer. */
export interface XrControl { active: boolean; toggle: () => void }
/** The view following the device's motion: only there for a VR video, on a device with a sensor. */
export interface GyroControl { active: boolean; toggle: () => void }

export interface PlayerControlsProps {
  video: HTMLVideoElement;
  visible: boolean;
  /** Any sign of life on the controls restarts the idle clock. */
  onWake: () => void;
  /** Keep the controls up: a drag, or the mouse resting on them. */
  onHold: (held: boolean) => void;
  title?: string;
  detail?: string;
  onClose?: () => void;
  extraControls?: ReactNode;
  prev?: PlayerPage | null;
  next?: PlayerPage | null;
  menu: PlayerMenuId | null;
  onMenu: (menu: PlayerMenuId | null) => void;
  tracks: SubtitleTrack[];
  trackId: string;
  onTrack: (id: string) => void;
  projection: Projection;
  detected: Projection;
  onProjection: (p: Projection) => void;
  onInfo?: () => void;
  xr: XrControl | null;
  gyro: GyroControl | null;
  fullscreen: boolean;
  onToggleFullscreen?: () => void;
  aspect?: number;
  previews: { frames: PreviewFrame[]; interval: number };
}

/** An icon with the current choice under it. A fixed width, so a longer choice never shifts its neighbours. */
function BadgeButton({ icon: Icon, badge, label, active, open, onClick }: {
  icon: typeof Globe; badge: string; label: string; active?: boolean; open: boolean;
  onClick: (e: React.MouseEvent<HTMLButtonElement>) => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`${PLAYER_BUTTON} w-12 flex-col gap-1 ${active ? 'text-cyan-300' : ''}`}
      title={label}
      aria-label={label}
      aria-haspopup="menu"
      aria-expanded={open}
    >
      <Icon className="w-5 h-5" />
      <span data-badge className="text-[10px] leading-none font-semibold whitespace-nowrap">{badge}</span>
    </button>
  );
}

const fade = (visible: boolean) =>
  `transition-opacity duration-200 motion-reduce:transition-none ${visible ? 'opacity-100' : 'opacity-0'}`;
// Hidden controls let taps through to the picture but stay focusable: Tab
// brings them back.
const reach = (visible: boolean) => (visible ? 'pointer-events-auto' : 'pointer-events-none');
// A bar's own fading edge is still picture to a finger; only what's on it isn't.
const barReach = (visible: boolean) => `pointer-events-none ${visible ? '*:pointer-events-auto' : ''}`;

const ROUND = 'flex items-center justify-center rounded-full bg-black/50 text-white hover:bg-black/70 transition-colors motion-reduce:transition-none focus-visible:outline-2 focus-visible:outline-cyan-400';

/**
 * Everything drawn over the picture. All of it is on screen at 360px: two
 * rows of controls around the seek bar on a phone (time + sound above it,
 * buttons below), one row from `sm` up - the same elements, reordered.
 */
export function PlayerControls(p: PlayerControlsProps) {
  const { video, visible, menu, onMenu, projection, detected, tracks, trackId } = p;
  const s = useVideoState(video);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const [scrub, setScrub] = useState<number | null>(null);
  const [anchor, setAnchor] = useState({ right: 12, bottom: 72 });
  const [volumeSettable] = useState(canSetVolume);
  const resting = useRef(false);
  const opener = useRef<HTMLElement | null>(null);

  const open = (id: PlayerMenuId) => (e: React.MouseEvent<HTMLButtonElement>) => {
    const root = rootRef.current!.getBoundingClientRect();
    const b = e.currentTarget.getBoundingClientRect();
    // Centred over its button, but never past the player's right edge
    setAnchor({ right: Math.max(12, root.right - (b.left + b.right) / 2 - 120), bottom: root.bottom - b.top + 8 });
    // Focus only goes back to the button if that is where it came from (a
    // keyboard): after a click, Space should still mean play/pause.
    opener.current = e.detail === 0 ? e.currentTarget : null;
    onMenu(menu === id ? null : id);
  };
  const { onWake } = p;
  const closeMenu = () => {
    onMenu(null);
    onWake();
    opener.current?.focus();
  };

  const { stereo } = splitProjection(projection);
  const vr = projection !== 'flat';
  const track = tracks.find(t => t.id === trackId) ?? null;
  const projectionLabel = PROJECTIONS.find(o => o.value === projection)?.label ?? projection;
  const silent = s.muted || s.volume === 0;
  const VolumeIcon = silent ? VolumeX : s.volume < 0.5 ? Volume1 : Volume2;
  const scrubbing = scrub !== null;
  // On a phone this row is where a drag's preview appears
  const underPreview = scrubbing ? 'max-sm:invisible' : '';
  const center = visible && !scrubbing && !s.failed;

  const menus: Record<PlayerMenuId, { title: string; value: string; options: MenuOption[]; pick: (v: string) => void }> = {
    speed: {
      title: 'Playback speed', value: String(s.rate), pick: v => setRate(video, Number(v)),
      options: rateOptions(s.rate).map(r => ({ value: String(r), label: r === 1 ? 'Normal (1×)' : `${r}×` })),
    },
    subtitles: {
      title: 'Subtitles', value: trackId, pick: p.onTrack,
      options: [{ value: '', label: 'Off' }, ...tracks.map(t => ({
        value: t.id, label: t.label, hint: t.kind === 'sidecar' ? `.${t.format}` : undefined,
      }))],
    },
    view: {
      title: 'View', value: projection, pick: v => p.onProjection(v as Projection),
      options: PROJECTIONS.map(o => ({ value: o.value, label: o.label, hint: o.value === detected ? 'auto' : undefined })),
    },
  };

  const seekBy = (d: number) => { seekTo(video, video.currentTime + d); onWake(); };

  // Resting the mouse on the bars keeps them; a finger has nowhere to rest.
  // Counted from a real move, not from `enter`: that also fires when the bar
  // appears under a mouse nobody is touching (it just clicked the file there).
  // Likewise `leave` fires when the bar hides under one, and must not wake it.
  const bar = {
    onPointerMove: (e: React.PointerEvent) => { if (e.pointerType === 'mouse') { resting.current = true; p.onHold(true); } },
    onPointerLeave: () => { if (resting.current) { resting.current = false; p.onHold(false); onWake(); } },
    onPointerDown: onWake,
    // A click must not leave the focus on its button, or the next Space
    // would press that again instead of pausing.
    onMouseDown: (e: React.MouseEvent) => { if ((e.target as HTMLElement).closest('button')) e.preventDefault(); },
  };

  return (
    <div ref={rootRef} className="absolute inset-0 z-10 pointer-events-none text-white">
      {/* Top: what is playing, and the way out */}
      <div
        {...bar}
        data-testid="top-bar"
        className={`absolute inset-x-0 top-0 flex items-start gap-1 bg-gradient-to-b from-black/80 to-transparent pb-8 pt-[max(0.5rem,env(safe-area-inset-top))] pl-[max(1rem,env(safe-area-inset-left))] pr-[max(0.5rem,env(safe-area-inset-right))] ${fade(visible)} ${barReach(visible)}`}
      >
        <div className="min-w-0 flex-1 min-h-11 flex flex-col justify-center">
          {p.title && <h3 className="text-sm sm:text-base font-medium truncate" title={p.title}>{p.title}</h3>}
          {p.detail && <p className="text-xs text-slate-300 truncate">{p.detail}</p>}
        </div>
        {/* Up here because the bottom row is full on a phone, the very place this is for */}
        {p.gyro && (
          <button
            type="button" onClick={() => { p.gyro!.toggle(); onWake(); }} aria-pressed={p.gyro.active}
            className={`${PLAYER_BUTTON} ${p.gyro.active ? 'text-cyan-300 bg-white/15' : ''}`}
            title={p.gyro.active ? 'Stop following the device’s motion' : 'Look around by moving the device'} aria-label="Look around by moving the device"
          >
            <Rotate3d className="w-5 h-5" />
          </button>
        )}
        {p.extraControls}
        {p.onClose && (
          <button type="button" onClick={p.onClose} className={PLAYER_BUTTON} title="Close" aria-label="Close">
            <X className="w-6 h-6" />
          </button>
        )}
      </div>

      {/* Middle: loading, failure, the big buttons */}
      {s.loading && !scrubbing && (
        <div className="absolute inset-0 flex items-center justify-center" role="status" aria-label="Loading">
          <Loader2 className="w-24 h-24 text-cyan-400/80 animate-spin motion-reduce:animate-none" strokeWidth={1} />
        </div>
      )}
      {s.failed && (
        <div role="alert" className="absolute inset-0 flex flex-col items-center justify-center gap-1 px-8 text-center">
          <p className="font-medium">This video can’t be played here</p>
          <p className="text-sm text-slate-300">The browser may not support its format, or the file is out of reach.</p>
        </div>
      )}
      <div {...bar} className={`absolute inset-0 flex items-center justify-center gap-6 pointer-events-none ${fade(center)}`}>
        <button
          type="button" onClick={() => seekBy(-SEEK_STEP)} aria-label={`Back ${SEEK_STEP} seconds`} tabIndex={-1}
          className={`${ROUND} w-12 h-12 hidden pointer-coarse:flex ${reach(center)}`}
        >
          <RotateCcw className="w-6 h-6" />
        </button>
        {/* Over a playing video only where fingers are: a mouse has the bar, and moving it shouldn't cover the picture */}
        <button
          type="button" onClick={() => togglePlay(video)} aria-label={s.playing ? 'Pause video' : 'Play video'} tabIndex={-1}
          className={`${ROUND} w-18 h-18 ${s.playing ? 'hidden pointer-coarse:flex' : 'flex'} ${reach(center)}`}
        >
          {s.playing ? <Pause className="w-9 h-9" fill="currentColor" /> : <Play className="w-9 h-9 ml-1" fill="currentColor" />}
        </button>
        <button
          type="button" onClick={() => seekBy(SEEK_STEP)} aria-label={`Forward ${SEEK_STEP} seconds`} tabIndex={-1}
          className={`${ROUND} w-12 h-12 hidden pointer-coarse:flex ${reach(center)}`}
        >
          <RotateCw className="w-6 h-6" />
        </button>
      </div>
      {([['prev', p.prev, ChevronLeft, 'left-[max(0.5rem,env(safe-area-inset-left))]'],
         ['next', p.next, ChevronRight, 'right-[max(0.5rem,env(safe-area-inset-right))]']] as const).map(([id, page, Icon, side]) => page && (
        <button
          key={id} type="button" {...bar} onClick={page.onClick} title={page.title}
          aria-label={`${id === 'prev' ? 'Previous' : 'Next'}: ${page.title}`}
          className={`${ROUND} absolute top-1/2 -translate-y-1/2 w-11 h-11 ${side} ${fade(visible && !scrubbing)} ${reach(visible && !scrubbing)}`}
        >
          <Icon className="w-6 h-6" />
        </button>
      ))}

      {/* Bottom: the controls */}
      <div
        {...bar}
        role="group"
        aria-label="Playback controls"
        data-testid="bottom-bar"
        className={`absolute inset-x-0 bottom-0 flex flex-wrap items-center bg-gradient-to-t from-black/85 via-black/60 to-transparent pt-8 pb-[max(0.25rem,env(safe-area-inset-bottom))] pl-[max(0.75rem,env(safe-area-inset-left))] pr-[max(0.75rem,env(safe-area-inset-right))] ${fade(visible)} ${barReach(visible)}`}
      >
        <div className="order-3 sm:order-1 w-full">
          <SeekBar
            time={s.time} duration={s.duration} buffered={s.buffered} aspect={p.aspect} stereo={stereo}
            frames={p.previews.frames} interval={p.previews.interval}
            onSeek={t => { seekTo(video, t); onWake(); }}
            onScrub={t => { setScrub(t); p.onHold(t !== null); }}
          />
        </div>
        <button
          type="button" onClick={() => togglePlay(video)} className={`${PLAYER_BUTTON} order-4 sm:order-2`}
          title={s.playing ? 'Pause (space)' : 'Play (space)'} aria-label={s.playing ? 'Pause' : 'Play'}
        >
          {s.playing ? <Pause className="w-6 h-6" fill="currentColor" /> : <Play className="w-6 h-6" fill="currentColor" />}
        </button>
        <div className={`order-2 sm:order-3 ${underPreview} ml-auto sm:ml-0 flex items-center`}>
          <button
            type="button" onClick={() => setMuted(video, !video.muted)} className={PLAYER_BUTTON}
            title={silent ? 'Unmute (M)' : 'Mute (M)'} aria-label={silent ? 'Unmute' : 'Mute'}
          >
            <VolumeIcon className="w-5 h-5" />
          </button>
          {volumeSettable && (
            <input
              type="range" min={0} max={1} step={0.05} value={s.muted ? 0 : s.volume}
              onChange={e => { setVolume(video, Number(e.target.value)); onWake(); }}
              className="w-24 h-11 accent-cyan-400 cursor-pointer" aria-label="Volume"
            />
          )}
        </div>
        <span className={`order-1 sm:order-4 ${underPreview} sm:ml-4 text-xs sm:text-sm tabular-nums whitespace-nowrap`}>
          {formatClock(scrub ?? s.time)} / {formatClock(s.duration)}
        </span>
        <div className="order-5 ml-auto flex items-center">
          {p.onInfo && (
            <button type="button" onClick={p.onInfo} className={PLAYER_BUTTON} title="Video details" aria-label="Video details">
              <Info className="w-5 h-5" />
            </button>
          )}
          <BadgeButton
            icon={Gauge} badge={`${s.rate}×`} label={`Playback speed: ${s.rate}×`} active={s.rate !== 1}
            open={menu === 'speed'} onClick={open('speed')}
          />
          {tracks.length > 0 && (
            <BadgeButton
              icon={Captions} badge={subtitleBadge(track)} label={`Subtitles: ${track?.label ?? 'Off'}`} active={!!track}
              open={menu === 'subtitles'} onClick={open('subtitles')}
            />
          )}
          <BadgeButton
            icon={Globe} badge={projectionBadge(projection)} label={`View: ${projectionLabel}`} active={vr}
            open={menu === 'view'} onClick={open('view')}
          />
          {p.xr && (
            <button
              type="button" onClick={p.xr.toggle} className={`${PLAYER_BUTTON} ${p.xr.active ? 'text-cyan-300' : ''}`}
              title={p.xr.active ? 'Leave the headset' : 'Watch in the headset'} aria-label={p.xr.active ? 'Leave the headset' : 'Watch in the headset'}
            >
              <Glasses className="w-5 h-5" />
            </button>
          )}
          {p.onToggleFullscreen && (
            <button
              type="button" onClick={p.onToggleFullscreen} className={PLAYER_BUTTON}
              title={p.fullscreen ? 'Exit fullscreen (F)' : 'Fullscreen (F)'} aria-label={p.fullscreen ? 'Exit fullscreen' : 'Fullscreen'}
            >
              {p.fullscreen ? <Minimize className="w-5 h-5" /> : <Maximize className="w-5 h-5" />}
            </button>
          )}
        </div>
      </div>

      {menu && (
        <div className="absolute inset-0 pointer-events-auto z-20">
          <PlayerMenu
            key={menu} title={menus[menu].title} options={menus[menu].options} value={menus[menu].value}
            onPick={menus[menu].pick} onClose={closeMenu} anchor={anchor}
          />
        </div>
      )}
    </div>
  );
}
