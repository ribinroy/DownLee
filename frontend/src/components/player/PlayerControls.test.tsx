import { describe, it, expect, vi, afterEach } from 'vitest';
import { useState } from 'react';
import { render, screen, fireEvent, within } from '@testing-library/react';
import { PlayerControls, type PlayerControlsProps, type PlayerMenuId } from './PlayerControls';
import type { SubtitleTrack } from '../../api/subtitles';

function makeVideo(duration = 125) {
  const video = document.createElement('video');
  Object.defineProperty(video, 'duration', { configurable: true, get: () => duration });
  video.play = vi.fn().mockResolvedValue(undefined);
  video.pause = vi.fn();
  return video;
}
const set = (video: HTMLVideoElement, prop: string, value: unknown) => Object.defineProperty(video, prop, { configurable: true, value });

const tracks: SubtitleTrack[] = [
  { id: 't1', label: 'English', lang: 'en', kind: 'sidecar', format: 'srt', forced: false, default: false },
  { id: 't2', label: 'A very long director’s commentary track name', lang: null, kind: 'embedded', format: 'ass', forced: false, default: false },
];

// The menu's open state is the player's; this stands in for it.
function Harness(props: PlayerControlsProps) {
  const [menu, setMenu] = useState<PlayerMenuId | null>(null);
  return <PlayerControls {...props} menu={menu} onMenu={m => { setMenu(m); props.onMenu(m); }} />;
}
function renderControls(over: Partial<PlayerControlsProps> = {}) {
  const video = over.video ?? makeVideo();
  const props: PlayerControlsProps = {
    video, visible: true, onWake: vi.fn(), onHold: vi.fn(), title: 'Movie.mkv', onClose: vi.fn(),
    menu: null, onMenu: vi.fn(), tracks, trackId: '', onTrack: vi.fn(),
    projection: 'flat', detected: 'flat', onProjection: vi.fn(), onInfo: vi.fn(),
    xr: { active: false, toggle: vi.fn() }, gyro: null, fullscreen: false, onToggleFullscreen: vi.fn(),
    previews: { frames: [], interval: 0 }, ...over,
  };
  const view = render(<Harness {...props} />);
  return { ...view, video, props, update: (o: Partial<PlayerControlsProps>) => view.rerender(<Harness {...props} {...o} />) };
}
const bar = () => within(screen.getByTestId('bottom-bar'));

afterEach(() => { vi.useRealTimers(); });

describe('PlayerControls - what is there', () => {
  it('every control is on screen at any width: none is hidden behind a breakpoint, all are 44px targets', () => {
    renderControls();
    const names = ['Play', 'Mute', 'Video details', 'Playback speed: 1×', 'Subtitles: Off', 'View: Flat', 'Watch in the headset', 'Fullscreen'];
    for (const name of names) {
      const button = bar().getByRole('button', { name });
      expect(button).toHaveClass('h-11', 'shrink-0');
      for (let el: Element | null = button; el && el !== document.body; el = el.parentElement) {
        expect(el.className).not.toMatch(/(^|\s)(hidden|(max-)?(sm|md|lg):hidden)(\s|$)/);
      }
    }
    expect(bar().getByLabelText('Volume')).toHaveClass('h-11');
    expect(bar().getByRole('slider', { name: 'Seek' })).toHaveClass('h-11');
    expect(screen.getByRole('button', { name: 'Close' })).toHaveClass('w-11', 'h-11');
    expect(screen.queryByRole('combobox')).toBeNull();
    // The bottom row on a phone, at its fullest: 4 plain (44) + 3 badged (48)
    // buttons, inside 360 px less 12 px either side
    expect(4 * 44 + 3 * 48).toBeLessThanOrEqual(360 - 24);
  });

  it('leaves out what does not apply', () => {
    renderControls({ tracks: [], xr: null, onToggleFullscreen: undefined, onInfo: undefined, onClose: undefined });
    for (const name of [/^Subtitles/, /headset/, /fullscreen/i, 'Video details', 'Close', /^Next/, /^Previous/]) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
  });

  it('has no volume slider where the browser ignores one (iOS), but still mutes', () => {
    vi.spyOn(HTMLMediaElement.prototype, 'volume', 'get').mockReturnValue(1);
    const { video } = renderControls();
    expect(screen.queryByLabelText('Volume')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Mute' }));
    expect(video.muted).toBe(true);
  });

  it('pages to the neighbours, by name', () => {
    const prev = vi.fn(); const next = vi.fn();
    renderControls({ prev: { title: 'a.mp4', onClick: prev }, next: { title: 'c.mp4', onClick: next } });
    fireEvent.click(screen.getByRole('button', { name: 'Previous: a.mp4' }));
    fireEvent.click(screen.getByTitle('c.mp4'));
    expect(prev).toHaveBeenCalledTimes(1);
    expect(next).toHaveBeenCalledTimes(1);
  });

  it('hidden, everything fades and lets the picture have the taps', () => {
    renderControls({ visible: false });
    for (const id of ['top-bar', 'bottom-bar']) {
      expect(screen.getByTestId(id)).toHaveClass('opacity-0', 'pointer-events-none', 'motion-reduce:transition-none');
      expect(screen.getByTestId(id)).not.toHaveClass('*:pointer-events-auto');
    }
    expect(screen.getByRole('button', { name: 'Play video' })).toHaveClass('pointer-events-none');
  });
});

describe('PlayerControls - playback', () => {
  it('mirrors the element: play/pause, the clock, the bar', () => {
    const { video } = renderControls();
    expect(screen.getByText('0:00 / 2:05')).toBeInTheDocument();
    fireEvent.click(bar().getByRole('button', { name: 'Play' }));
    expect(video.play).toHaveBeenCalledTimes(1);
    set(video, 'paused', false);
    fireEvent(video, new Event('play'));
    fireEvent.click(bar().getByRole('button', { name: 'Pause' }));
    fireEvent.click(screen.getByRole('button', { name: 'Pause video' }));
    expect(video.pause).toHaveBeenCalledTimes(2);
    video.currentTime = 65;
    fireEvent(video, new Event('timeupdate'));
    expect(screen.getByText('1:05 / 2:05')).toBeInTheDocument();
    expect(screen.getByRole('slider', { name: 'Seek' })).toHaveAttribute('aria-valuenow', '65');
  });

  it('shows hours when there are any, and copes with a length that comes later', () => {
    const video = makeVideo(NaN);
    renderControls({ video });
    expect(screen.getByText('0:00 / 0:00')).toBeInTheDocument();
    Object.defineProperty(video, 'duration', { configurable: true, get: () => 3661 });
    fireEvent(video, new Event('durationchange'));
    expect(screen.getByText('0:00 / 1:01:01')).toBeInTheDocument();
  });

  it('the big buttons step five seconds, and stay off a playing picture unless fingers are the pointer', () => {
    const { video, props } = renderControls();
    video.currentTime = 50;
    fireEvent.click(screen.getByRole('button', { name: 'Forward 5 seconds' }));
    expect(video.currentTime).toBe(55);
    fireEvent.click(screen.getByRole('button', { name: 'Back 5 seconds' }));
    expect(video.currentTime).toBe(50);
    expect(props.onWake).toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Back 5 seconds' })).toHaveClass('hidden', 'pointer-coarse:flex');
    expect(screen.getByRole('button', { name: 'Play video' })).not.toHaveClass('hidden');
    set(video, 'paused', false);
    fireEvent(video, new Event('play'));
    expect(screen.getByRole('button', { name: 'Pause video' })).toHaveClass('hidden', 'pointer-coarse:flex');
  });

  it('mute and volume follow and drive the element', () => {
    const { video } = renderControls();
    const slider = screen.getByLabelText('Volume') as HTMLInputElement;
    fireEvent.click(screen.getByRole('button', { name: 'Mute' }));
    fireEvent(video, new Event('volumechange'));
    expect(screen.getByTitle('Unmute (M)')).toBeInTheDocument();
    expect(slider.value).toBe('0');
    fireEvent.change(slider, { target: { value: '0.3' } });
    expect(video.volume).toBeCloseTo(0.3);
    expect(video.muted).toBe(false);
    fireEvent(video, new Event('volumechange'));
    expect(screen.getByRole('button', { name: 'Mute' }).querySelector('svg')).toHaveClass('lucide-volume-1');
  });

  it('dragging the bar shows that time, clears the middle, holds the controls, and seeks at the end', () => {
    const { video, props } = renderControls();
    const seek = screen.getByRole('slider', { name: 'Seek' });
    vi.spyOn(seek, 'getBoundingClientRect').mockReturnValue({ left: 0, width: 125, right: 125, top: 0, bottom: 44, height: 44, x: 0, y: 0, toJSON: () => ({}) });
    fireEvent.pointerDown(seek, { pointerId: 1, clientX: 70, button: 0 });
    expect(screen.getByText('1:10 / 2:05')).toBeInTheDocument();
    expect(props.onHold).toHaveBeenLastCalledWith(true);
    expect(screen.getByRole('button', { name: 'Play video' }).parentElement).toHaveClass('opacity-0');
    fireEvent.pointerUp(seek, { pointerId: 1, clientX: 80 });
    expect(video.currentTime).toBe(80);
    expect(props.onHold).toHaveBeenLastCalledWith(false);
  });

  it('spins while it waits for data, and says so when the file cannot be played', () => {
    const { video } = renderControls();
    expect(screen.queryByRole('status')).toBeNull();
    fireEvent(video, new Event('waiting'));
    expect(screen.getByRole('status', { name: 'Loading' })).toBeInTheDocument();
    fireEvent(video, new Event('playing'));
    expect(screen.queryByRole('status')).toBeNull();
    fireEvent(video, new Event('waiting'));
    fireEvent(video, new Event('error'));
    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.getByRole('alert')).toHaveTextContent('This video can’t be played here');
    fireEvent(video, new Event('loadstart'));
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('a click leaves the focus where it was, so Space goes on meaning pause', () => {
    renderControls();
    expect(fireEvent.mouseDown(screen.getByRole('button', { name: 'Mute' }))).toBe(false);
    expect(fireEvent.mouseDown(screen.getByLabelText('Volume'))).toBe(true);
  });
});

describe('PlayerControls - choices as an icon and a badge', () => {
  it('the badge is the short form, the name and tooltip the full one, in a width that never changes', () => {
    const { update } = renderControls({ projection: '180-sbs', detected: '180-sbs', trackId: 't1' });
    const view = screen.getByRole('button', { name: 'View: 180° side by side' });
    expect(view).toHaveTextContent(/^180 SBS$/);
    expect(view).toHaveAttribute('title', 'View: 180° side by side');
    expect(view).toHaveClass('w-12', 'text-cyan-300');
    expect(screen.getByRole('button', { name: 'Subtitles: English' })).toHaveTextContent(/^EN$/);
    update({ projection: 'flat', trackId: 't2' });
    expect(screen.getByRole('button', { name: 'View: Flat' })).toHaveClass('w-12');
    expect(screen.getByRole('button', { name: /director’s commentary/ })).toHaveTextContent(/^On$/);
  });

  it('speed works the same way, an odd speed included', () => {
    const { video } = renderControls();
    fireEvent.click(screen.getByRole('button', { name: 'Playback speed: 1×' }));
    expect(screen.getAllByRole('menuitemradio').map(o => o.textContent)).toEqual(['0.5×', '0.75×', 'Normal (1×)', '1.25×', '1.5×', '2×']);
    fireEvent.click(screen.getByRole('menuitemradio', { name: '1.5×' }));
    expect(video.playbackRate).toBe(1.5);
    expect(screen.queryByRole('menu')).toBeNull();
    video.playbackRate = 3;
    fireEvent(video, new Event('ratechange'));
    expect(screen.getByRole('button', { name: 'Playback speed: 3×' })).toHaveTextContent(/^3×$/);
  });

  it('a menu ticks the current choice, reports a pick and closes', () => {
    const { props } = renderControls({ projection: '360-mono', detected: '180-sbs' });
    const button = screen.getByRole('button', { name: 'View: 360° mono' });
    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('menu', { name: 'View' })).toBeInTheDocument();
    const checked = screen.getByRole('menuitemradio', { checked: true });
    expect(checked).toHaveTextContent('360° mono');
    expect(checked).toHaveFocus();
    // "auto" is on the detected one, in the menu only
    expect(screen.getByRole('menuitemradio', { name: /180° side by side/ })).toHaveTextContent('auto');
    fireEvent.click(screen.getByRole('menuitemradio', { name: '180° mono' }));
    expect(props.onProjection).toHaveBeenCalledWith('180-mono');
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('is a sheet on a phone and a popover from sm up', () => {
    renderControls();
    fireEvent.click(screen.getByRole('button', { name: 'Subtitles: Off' }));
    expect(screen.getByTestId('player-menu')).toHaveClass('inset-x-0', 'bottom-0', 'sm:w-60', 'sm:bottom-[var(--menu-bottom)]');
    expect(screen.getByRole('button', { name: 'Close menu' })).toHaveClass('sm:hidden');
    fireEvent.click(screen.getByTestId('menu-backdrop'));
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('the arrows move in the menu and never reach the player; Escape closes only the menu', () => {
    const outer = vi.fn();
    window.addEventListener('keydown', outer);
    document.addEventListener('keydown', outer);
    try {
      renderControls();
      fireEvent.click(screen.getByRole('button', { name: 'Subtitles: Off' }), { detail: 1 });
      const items = screen.getAllByRole('menuitemradio');
      const key = (k: string) => fireEvent.keyDown(document.activeElement!, { key: k });
      key('ArrowDown'); expect(items[1]).toHaveFocus();
      key('End'); expect(items[2]).toHaveFocus();
      key('ArrowDown'); expect(items[0]).toHaveFocus();
      key('ArrowUp'); expect(items[2]).toHaveFocus();
      key('Home'); expect(items[0]).toHaveFocus();
      key('Escape');
      expect(screen.queryByRole('menu')).toBeNull();
      expect(outer).not.toHaveBeenCalled();
      expect(screen.getByRole('button', { name: 'Subtitles: Off' })).not.toHaveFocus();
    } finally {
      window.removeEventListener('keydown', outer);
      document.removeEventListener('keydown', outer);
    }
  });

  it('opened from the keyboard, it hands the focus back to its button', () => {
    renderControls();
    const button = screen.getByRole('button', { name: 'View: Flat' });
    fireEvent.click(button, { detail: 0 });
    fireEvent.keyDown(document.activeElement!, { key: 'Tab' });
    expect(screen.queryByRole('menu')).toBeNull();
    expect(button).toHaveFocus();
  });

  it('closes when the window changes shape under it', () => {
    renderControls();
    fireEvent.click(screen.getByRole('button', { name: 'View: Flat' }));
    fireEvent(window, new Event('resize'));
    expect(screen.queryByRole('menu')).toBeNull();
  });
});

describe('PlayerControls - fullscreen and headset', () => {
  it('offers looking around by motion at the top, only where there is a sensor', () => {
    const { update } = renderControls();
    const name = 'Look around by moving the device';
    expect(screen.queryByRole('button', { name })).toBeNull();
    const toggle = vi.fn();
    update({ gyro: { active: false, toggle } });
    // Not in the bottom row, which is full on a phone
    const button = within(screen.getByTestId('top-bar')).getByRole('button', { name });
    expect(button).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(button);
    expect(toggle).toHaveBeenCalledTimes(1);
    update({ gyro: { active: true, toggle } });
    expect(screen.getByRole('button', { name })).toHaveAttribute('aria-pressed', 'true');
  });

  it('mirror the player and call it', () => {
    const { props, update } = renderControls();
    fireEvent.click(screen.getByTitle('Fullscreen (F)'));
    expect(props.onToggleFullscreen).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'Watch in the headset' }));
    expect(props.xr!.toggle).toHaveBeenCalledTimes(1);
    update({ fullscreen: true, xr: { active: true, toggle: vi.fn() } });
    expect(screen.getByRole('button', { name: 'Exit fullscreen' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Leave the headset' })).toHaveClass('text-cyan-300');
  });
});
