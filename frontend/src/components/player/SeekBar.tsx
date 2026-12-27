import { useRef, useState } from 'react';
import { clampBubble, nearestFrame, previewSize, type PreviewFrame } from '../../utils/player';
import { formatClock } from '../../utils/mediaInfo';
import type { Stereo } from '../../utils/vr';

interface SeekBarProps {
  time: number;
  duration: number;
  /** End of the buffered stretch, in seconds. */
  buffered: number;
  frames: PreviewFrame[];
  /** Seconds between pictures, from the server. */
  interval: number;
  aspect?: number;
  stereo: Stereo;
  onSeek: (time: number) => void;
  /** The time under the finger while dragging, null once let go. */
  onScrub: (time: number | null) => void;
}

const TIME_ONLY_W = 72;

/**
 * The seek bar: a 44px-tall strip to grab, whatever the thickness drawn. A
 * drag moves the handle and the preview, and seeks once on release - seeking
 * all the way along would ask a spinning disk for every point in between.
 */
export function SeekBar({ time, duration, buffered, frames, interval, aspect, stereo, onSeek, onScrub }: SeekBarProps) {
  const barRef = useRef<HTMLDivElement | null>(null);
  const [point, setPoint] = useState<{ x: number; width: number; time: number } | null>(null);
  const [dragging, setDragging] = useState(false);

  const read = (e: React.PointerEvent) => {
    const r = barRef.current!.getBoundingClientRect();
    const x = Math.min(Math.max(0, e.clientX - r.left), r.width);
    return { x, width: r.width, time: r.width ? (x / r.width) * duration : 0 };
  };
  const finish = () => { setDragging(false); setPoint(null); onScrub(null); };

  const shown = dragging && point ? point.time : time;
  const pct = (t: number) => `${duration ? Math.min(100, (t / duration) * 100) : 0}%`;

  const frame = point ? nearestFrame(frames, point.time, interval) : null;
  const size = previewSize(aspect, stereo);
  const bubbleW = frame ? size.width : TIME_ONLY_W;

  const onKeyDown = (e: React.KeyboardEvent) => {
    // Left/right are the player's own keys everywhere; the rest a slider owes.
    const to = ({
      Home: 0, End: duration, PageUp: time + 30, PageDown: time - 30, ArrowUp: time + 5, ArrowDown: time - 5,
    } as Record<string, number>)[e.key];
    if (to === undefined) return;
    e.preventDefault();
    onSeek(to);
  };

  return (
    <div
      ref={barRef}
      role="slider"
      tabIndex={0}
      aria-label="Seek"
      aria-valuemin={0}
      aria-valuemax={Math.round(duration)}
      aria-valuenow={Math.round(shown)}
      aria-valuetext={`${formatClock(shown)} of ${formatClock(duration)}`}
      className="group/seek relative w-full h-11 flex items-center cursor-pointer touch-none select-none rounded focus-visible:outline-2 focus-visible:outline-cyan-400"
      onKeyDown={onKeyDown}
      onPointerDown={e => {
        if (!duration || e.button > 0) return;
        e.currentTarget.setPointerCapture?.(e.pointerId);
        const p = read(e);
        setPoint(p);
        setDragging(true);
        onScrub(p.time);
      }}
      onPointerMove={e => {
        if (!duration || (!dragging && e.pointerType === 'touch')) return;
        const p = read(e);
        setPoint(p);
        if (dragging) onScrub(p.time);
      }}
      onPointerUp={e => {
        if (!dragging) return;
        onSeek(read(e).time);
        finish();
      }}
      onPointerCancel={finish}
      onPointerLeave={() => { if (!dragging) setPoint(null); }}
    >
      {point && (
        <div
          data-testid="seek-preview"
          className="absolute bottom-full -mb-1 -translate-x-1/2 flex flex-col items-center pointer-events-none"
          style={{ left: clampBubble(point.x, bubbleW, point.width), width: bubbleW }}
        >
          {frame && (
            <div
              className="relative overflow-hidden rounded-lg bg-black shadow-xl ring-1 ring-white/40"
              style={size}
            >
              {/* The picture is the whole frame; a stereo file shows its left eye (left / top half). */}
              <img
                src={frame.url}
                alt=""
                draggable={false}
                className="absolute top-0 left-0 max-w-none"
                style={{ width: stereo === 'sbs' ? '200%' : '100%', height: stereo === 'tb' ? '200%' : '100%' }}
              />
            </div>
          )}
          <span className="mt-1 px-2 py-0.5 rounded-md bg-black/80 text-white text-xs font-medium tabular-nums">
            {formatClock(point.time)}
          </span>
        </div>
      )}

      <div className={`relative w-full rounded-full bg-white/25 transition-[height] motion-reduce:transition-none ${dragging ? 'h-2.5' : 'h-1.5 group-hover/seek:h-2.5'}`}>
        <div data-testid="seek-buffered" className="absolute inset-y-0 left-0 rounded-full bg-white/35" style={{ width: pct(buffered) }} />
        <div className="absolute inset-y-0 left-0 rounded-full bg-cyan-400" style={{ width: pct(shown) }} />
        <div
          className={`absolute top-1/2 w-4 h-4 -ml-2 -translate-y-1/2 rounded-full bg-white shadow-md transition-transform motion-reduce:transition-none ${dragging ? 'scale-150' : 'group-hover/seek:scale-125'}`}
          style={{ left: pct(shown) }}
        />
      </div>
    </div>
  );
}
