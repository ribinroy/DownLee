import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, fireEvent, waitFor, act } from '@testing-library/react';
import * as subtitles from '../api/subtitles';
import * as seekPreviews from '../api/seekPreviews';
import * as vr from '../api/vr';
import { renderWithClient } from '../test/queryWrapper';
import { VideoPlayer } from './VideoPlayer';

// jsdom cannot decode video; the three.js renderer is replaced by a stub that
// only reports what it was handed. Nothing here asserts on playback.
vi.mock('./VRVideoPlayer', () => ({
  VRVideoPlayer: ({ projection, subtitle, raiseSubtitle, onTap }: { projection: string; subtitle: string; raiseSubtitle?: boolean; onTap?: () => void }) => (
    <div data-testid="vr-player" data-projection={projection} data-subtitle={subtitle} data-raised={String(raiseSubtitle)} onClick={onTap} />
  ),
}));
vi.mock('../api/seekPreviews', async (orig) => ({ ...(await orig<typeof seekPreviews>()), requestSeekPreviews: vi.fn() }));
vi.mock('../api/subtitles', async (orig) => ({
  ...(await orig<typeof subtitles>()),
  listSubtitleTracks: vi.fn(),
  getSubtitleUrl: (_s: unknown, id: string) => `/sub/${id}`,
}));
vi.mock('./VideoInfoPanel', () => ({
  VideoInfoPanel: ({ source, name, onClose }: { source: unknown; name: string; onClose: () => void }) => (
    <div data-testid="info-panel" data-source={JSON.stringify(source)} data-name={name}>
      <button onClick={onClose}>close info</button>
    </div>
  ),
}));
vi.mock('../api/vr', () => ({ fetchDownloadProjection: vi.fn(), saveDownloadProjection: vi.fn() }));

// jsdom's textTracks list is always empty, so stand in a TextTrack per
// <track> element - stable per element, so a mode set in one effect run is
// what the next one reads.
interface FakeTrack { id: string; mode: string; activeCues: { text: string }[]; listeners: Set<() => void>; addEventListener: (t: string, f: () => void) => void; removeEventListener: (t: string, f: () => void) => void }
const fakeTracks = new WeakMap<Element, FakeTrack>();
const trackOf = (el: Element): FakeTrack => {
  let t = fakeTracks.get(el);
  if (!t) {
    t = {
      id: el.id, mode: 'disabled', activeCues: [], listeners: new Set(),
      addEventListener: (_e, f) => { t!.listeners.add(f); },
      removeEventListener: (_e, f) => { t!.listeners.delete(f); },
    };
    fakeTracks.set(el, t);
  }
  return t;
};
const textTracksDesc = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, 'textTracks')!;

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  vi.mocked(subtitles.listSubtitleTracks).mockResolvedValue([]);
  vi.mocked(seekPreviews.requestSeekPreviews).mockResolvedValue({ state: 'none', version: null, duration: null, interval: null, frames: [] });
  vi.mocked(vr.fetchDownloadProjection).mockResolvedValue({ projection: null, detected: 'flat', lens: null });
  vi.mocked(vr.saveDownloadProjection).mockResolvedValue({ projection: null });
  Object.defineProperty(HTMLMediaElement.prototype, 'textTracks', {
    configurable: true,
    get(this: HTMLMediaElement) { return Array.from(this.querySelectorAll('track')).map(trackOf); },
  });
});
afterEach(() => {
  Object.defineProperty(HTMLMediaElement.prototype, 'textTracks', textTracksDesc);
  delete (document as { fullscreenEnabled?: boolean }).fullscreenEnabled;
});

const enableFullscreen = () => {
  Object.defineProperty(document, 'fullscreenEnabled', { configurable: true, value: true });
  const request = vi.fn().mockResolvedValue(undefined);
  const exit = vi.fn().mockResolvedValue(undefined);
  Element.prototype.requestFullscreen = request;
  document.exitFullscreen = exit;
  return { request, exit };
};

// The choice is the button's name ("View: Flat") and, in short, its badge.
const viewButton = () => screen.getByRole('button', { name: /^View: / });
const view = () => viewButton().getAttribute('aria-label')!.slice('View: '.length);
const subtitleButton = () => screen.queryByRole('button', { name: /^Subtitles: / });
const pick = (button: HTMLElement, option: string | RegExp) => {
  fireEvent.click(button);
  fireEvent.click(screen.getByRole('menuitemradio', { name: option }));
};
const pickView = (option: string | RegExp) => pick(viewButton(), option);

describe('VideoPlayer - view picker', () => {
  it('draws a flat video in the renderer too, on a plane, with the native element hidden', async () => {
    renderWithClient(<VideoPlayer src="/v.mp4" name="holiday.mp4" />);
    const video = document.querySelector('video')!;
    expect(video).toHaveAttribute('src', '/v.mp4');
    expect(video).not.toHaveAttribute('controls');
    expect(video).toHaveClass('hidden');
    expect(view()).toBe('Flat');
    expect(await screen.findByTestId('vr-player')).toHaveAttribute('data-projection', 'flat');
    // No toolbar and no native selects any more
    expect(screen.queryByRole('combobox')).toBeNull();
  });

  it('guesses VR from the filename, marks that choice "auto" in the menu only, and hands it to the renderer', async () => {
    renderWithClient(<VideoPlayer src="/v.mp4" name="trip_180_sbs.mp4" />);
    expect(view()).toBe('180° side by side');
    expect(viewButton()).toHaveTextContent(/^180 SBS$/);
    expect(await screen.findByTestId('vr-player')).toHaveAttribute('data-projection', '180-sbs');
    fireEvent.click(viewButton());
    const chosen = screen.getByRole('menuitemradio', { checked: true });
    expect(chosen).toHaveTextContent('180° side by sideauto');
    expect(screen.getAllByText('auto')).toHaveLength(1);
  });

  it('a manual pick is remembered for the file; picking the guess again forgets it', async () => {
    renderWithClient(<VideoPlayer src="/v.mp4" name="trip_180_sbs.mp4" />);
    pickView('360° mono');
    expect(view()).toBe('360° mono');
    expect(localStorage.getItem('downlee:projection:trip_180_sbs.mp4')).toBe('360-mono');
    expect(await screen.findByTestId('vr-player')).toHaveAttribute('data-projection', '360-mono');
    pickView(/^180° side by side/);
    expect(localStorage.getItem('downlee:projection:trip_180_sbs.mp4')).toBeNull();
  });

  it('starts from the remembered pick', () => {
    localStorage.setItem('downlee:projection:plain.mp4', '180-tb');
    renderWithClient(<VideoPlayer src="/v.mp4" name="plain.mp4" />);
    expect(view()).toBe('180° top/bottom');
  });

  it('for a download, the pick is saved on the server too and the server\'s pick is used', async () => {
    vi.mocked(vr.fetchDownloadProjection).mockResolvedValue({ projection: '360-sbs', detected: 'flat', lens: null });
    renderWithClient(<VideoPlayer src="/v.mp4" name="plain.mp4" subtitles={{ downloadId: 9 }} />);
    await waitFor(() => expect(view()).toBe('360° side by side'));
    expect(vr.fetchDownloadProjection).toHaveBeenCalledWith(9);

    pickView('180° mono');
    await waitFor(() => expect(vr.saveDownloadProjection).toHaveBeenCalledWith(9, '180-mono'));
    pickView(/^Flat/);
    // 'flat' is the guess, so the pick is cleared rather than stored
    await waitFor(() => expect(vr.saveDownloadProjection).toHaveBeenLastCalledWith(9, null));
  });

  it('a new file resets the pick', () => {
    localStorage.setItem('downlee:projection:a.mp4', '180-tb');
    const { rerender } = renderWithClient(<VideoPlayer src="/a.mp4" name="a.mp4" />);
    expect(view()).toBe('180° top/bottom');
    rerender(<VideoPlayer src="/b.mp4" name="b.mp4" />);
    expect(view()).toBe('Flat');
  });
});

describe('VideoPlayer - subtitles', () => {
  const tracks: subtitles.SubtitleTrack[] = [
    { id: 't1', label: 'English', lang: 'en', kind: 'sidecar', format: 'srt', forced: false, default: false },
    { id: 't2', label: 'Deutsch', lang: 'de', kind: 'embedded', format: 'ass', forced: false, default: false },
  ];

  it('offers no subtitle picker without tracks, nor without a source', async () => {
    renderWithClient(<VideoPlayer src="/v.mp4" name="a.mp4" />);
    expect(subtitleButton()).toBeNull();
    expect(subtitles.listSubtitleTracks).not.toHaveBeenCalled();
    renderWithClient(<VideoPlayer src="/v.mp4" name="a.mp4" subtitles={{ path: '/x/a.mp4' }} />);
    await waitFor(() => expect(subtitles.listSubtitleTracks).toHaveBeenCalledWith({ path: '/x/a.mp4' }));
    expect(subtitleButton()).toBeNull();
  });

  it('lists the tracks (sidecars with their format), renders <track> elements and switches the chosen one on (hidden: the renderer paints it)', async () => {
    vi.mocked(subtitles.listSubtitleTracks).mockResolvedValue(tracks);
    renderWithClient(<VideoPlayer src="/v.mp4" name="a.mp4" subtitles={{ path: '/x/a.mp4' }} />);
    const button = await screen.findByRole('button', { name: 'Subtitles: Off' });
    expect(button).toHaveTextContent(/^Off$/);
    fireEvent.click(button);
    expect(screen.getAllByRole('menuitemradio').map(o => o.textContent)).toEqual(['Off', 'English.srt', 'Deutsch']);
    fireEvent.click(button);

    const els = document.querySelectorAll('track');
    expect(Array.from(els).map(t => t.id)).toEqual(['sub-t1', 'sub-t2']);
    expect(els[0]).toHaveAttribute('src', '/sub/t1');
    expect(els[0]).toHaveAttribute('srclang', 'en');
    await waitFor(() => expect(trackOf(els[0]).mode).toBe('disabled'));

    pick(button, 'Deutsch');
    await waitFor(() => expect(trackOf(els[1]).mode).toBe('hidden'));
    expect(button).toHaveTextContent(/^DE$/);
    expect(button).toHaveAttribute('title', 'Subtitles: Deutsch');
    expect(trackOf(els[0]).mode).toBe('disabled');
    pick(button, 'Off');
    await waitFor(() => expect(trackOf(els[1]).mode).toBe('disabled'));
  });

  it('the track is hidden (not painted) and its cues go to the renderer', async () => {
    vi.mocked(subtitles.listSubtitleTracks).mockResolvedValue(tracks);
    renderWithClient(<VideoPlayer src="/v.mp4" name="a_180_sbs.mp4" subtitles={{ path: '/x/a.mp4' }} />);
    const button = await screen.findByRole('button', { name: 'Subtitles: Off' });
    pick(button, /^English/);
    const track = trackOf(document.querySelector('track#sub-t1')!);
    await waitFor(() => expect(track.mode).toBe('hidden'));

    track.activeCues = [{ text: 'Hello' }, { text: 'there' }];
    act(() => { track.listeners.forEach(f => f()); });
    expect(await screen.findByTestId('vr-player')).toHaveAttribute('data-subtitle', 'Hello\nthere');

    // Switching tracks drops the old track's line at once
    pick(button, 'Deutsch');
    await waitFor(() => expect(screen.getByTestId('vr-player')).toHaveAttribute('data-subtitle', ''));
  });
});

describe('VideoPlayer - fullscreen', () => {
  it('has no fullscreen button where the browser does not allow it', async () => {
    renderWithClient(<VideoPlayer src="/v.mp4" name="a.mp4" />);
    await screen.findByTestId('vr-player');
    expect(screen.queryByRole('button', { name: /fullscreen/i })).toBeNull();
    fireEvent.keyDown(window, { key: 'f' });
    expect(Element.prototype.requestFullscreen).toBeUndefined();
  });

  it('the button and the F key both toggle fullscreen on the whole player', async () => {
    const { request, exit } = enableFullscreen();
    renderWithClient(<VideoPlayer src="/v.mp4" name="a.mp4" />);
    const button = await screen.findByRole('button', { name: 'Fullscreen' });
    expect(screen.getAllByRole('button', { name: /fullscreen/i })).toHaveLength(1);
    fireEvent.click(button);
    expect(request).toHaveBeenCalledTimes(1);
    const wrap = request.mock.instances[0] as Element;
    expect(wrap.contains(document.querySelector('video'))).toBe(true);
    expect(wrap.contains(viewButton())).toBe(true);   // the controls come along

    fireEvent.keyDown(window, { key: 'F' });
    expect(request).toHaveBeenCalledTimes(2);

    // The browser reports we are in; the button flips to exit and F now exits
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => wrap });
    fireEvent(document, new Event('fullscreenchange'));
    await screen.findByRole('button', { name: 'Exit fullscreen' });
    expect(screen.getByTitle('Exit fullscreen (F)')).toBeInTheDocument();
    fireEvent.keyDown(window, { key: 'f' });
    expect(exit).toHaveBeenCalledTimes(1);
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => null });
    fireEvent(document, new Event('fullscreenchange'));
    await screen.findByRole('button', { name: 'Fullscreen' });
  });

  it('ignores F typed into a form field', () => {
    const { request } = enableFullscreen();
    renderWithClient(<><input aria-label="search" /><VideoPlayer src="/v.mp4" name="a.mp4" /></>);
    fireEvent.keyDown(screen.getByLabelText('search'), { key: 'f' });
    fireEvent.keyDown(screen.getByLabelText('Volume'), { key: 'f' });
    fireEvent.keyDown(window, { key: 'f', ctrlKey: true });
    expect(request).not.toHaveBeenCalled();
  });
});

describe('VideoPlayer - misc', () => {
  it('passes video errors up and renders extra controls', () => {
    const onError = vi.fn();
    renderWithClient(<VideoPlayer src="/v.mp4" name="a.mp4" onError={onError} autoPlay={false} extraControls={<button>Download</button>} />);
    const video = document.querySelector('video')!;
    expect(video).not.toHaveAttribute('autoplay');
    fireEvent.error(video);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: 'Download' })).toBeInTheDocument();
  });

  it('uses the decoded aspect ratio to settle the stereo layout', async () => {
    // "VR" alone says 180° side by side; a 1:2 frame (two 1:1 eyes stacked) can only be top/bottom
    renderWithClient(<VideoPlayer src="/v.mp4" name="scene_vr.mp4" />);
    expect(view()).toBe('180° side by side');
    const video = document.querySelector('video')!;
    Object.defineProperty(video, 'videoWidth', { value: 2048 });
    Object.defineProperty(video, 'videoHeight', { value: 4096 });
    fireEvent.loadedMetadata(video);
    await waitFor(() => expect(view()).toBe('180° top/bottom'));
  });
});

describe('VideoPlayer - details (i)', () => {
  it('offers the details for a file it knows the source of, over the player', async () => {
    const { rerender } = renderWithClient(<VideoPlayer src="/v.mp4" name="a.mkv" subtitles={{ downloadId: 9 }} />);
    expect(screen.queryByTestId('info-panel')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Video details' }));
    const panel = screen.getByTestId('info-panel');
    expect(panel).toHaveAttribute('data-source', '{"downloadId":9}');
    expect(panel).toHaveAttribute('data-name', 'a.mkv');
    // Drawn inside the player's own box, so fullscreen keeps it
    expect(panel.parentElement).toHaveClass('relative');
    fireEvent.click(screen.getByText('close info'));
    expect(screen.queryByTestId('info-panel')).toBeNull();

    // A new file closes it
    fireEvent.click(screen.getByRole('button', { name: 'Video details' }));
    rerender(<VideoPlayer src="/w.mp4" name="b.mkv" subtitles={{ path: '/b.mkv' }} />);
    expect(screen.queryByTestId('info-panel')).toBeNull();
  });

  it('has no details button without a source to probe', () => {
    renderWithClient(<VideoPlayer src="/v.mp4" name="a.mkv" />);
    expect(screen.queryByRole('button', { name: 'Video details' })).toBeNull();
  });
});

describe('VideoPlayer - when the controls show', () => {
  const bar = () => screen.getByTestId('bottom-bar');
  const start = () => {
    const video = document.querySelector('video')!;
    Object.defineProperty(video, 'paused', { configurable: true, value: false });
    fireEvent(video, new Event('play'));
    return video;
  };
  const wait = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  it('stays while paused, fades a few seconds into playback, and returns on move, key and focus', async () => {
    renderWithClient(<VideoPlayer src="/v.mp4" name="a.mp4" />);
    wait(60_000);
    expect(bar()).toHaveClass('opacity-100');
    const video = start();
    wait(2900);
    expect(bar()).toHaveClass('opacity-100');
    wait(200);
    // Taps go through to the picture, but Tab can still land on a button
    expect(bar()).toHaveClass('opacity-0', 'pointer-events-none');
    expect(bar()).not.toHaveAttribute('inert');
    fireEvent.pointerMove(screen.getByTestId('player'), { pointerType: 'mouse' });
    expect(bar()).toHaveClass('opacity-100');
    wait(3100);
    fireEvent.pointerMove(screen.getByTestId('player'), { pointerType: 'touch' });   // a finger turning the sphere
    expect(bar()).toHaveClass('opacity-0');
    fireEvent.keyDown(window, { key: 'm' });
    expect(bar()).toHaveClass('opacity-100');
    wait(3100);
    act(() => { viewButton().focus(); });
    expect(bar()).toHaveClass('opacity-100');
    wait(3100);
    expect(bar()).toHaveClass('opacity-0');
    Object.defineProperty(video, 'paused', { configurable: true, value: true });
    fireEvent(video, new Event('pause'));
    wait(60_000);
    expect(bar()).toHaveClass('opacity-100');
  });

  it('a tap on the picture shows them and puts them away; paused, it leaves them', async () => {
    renderWithClient(<VideoPlayer src="/v.mp4" name="a.mp4" />);
    await act(async () => { await vi.dynamicImportSettled(); });
    const picture = screen.getByTestId('vr-player');
    fireEvent.click(picture);
    expect(bar()).toHaveClass('opacity-100');
    start();
    fireEvent.click(picture);
    expect(bar()).toHaveClass('opacity-0');
    expect(picture).toHaveAttribute('data-raised', 'false');
    fireEvent.click(picture);
    expect(bar()).toHaveClass('opacity-100');
    expect(picture).toHaveAttribute('data-raised', 'true');
  });

  it('an open menu, the open details, a drag on the bar and a resting mouse all hold them', () => {
    renderWithClient(<VideoPlayer src="/v.mp4" name="a.mp4" subtitles={{ path: '/a.mp4' }} />);
    start();
    fireEvent.click(viewButton());
    wait(10_000);
    expect(bar()).toHaveClass('opacity-100');
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('menu')).toBeNull();
    wait(2900);
    expect(bar()).toHaveClass('opacity-100');
    wait(200);
    expect(bar()).toHaveClass('opacity-0');

    fireEvent.click(screen.getByRole('button', { name: 'Video details' }));
    wait(10_000);
    expect(bar()).toHaveClass('opacity-100');
    fireEvent.click(screen.getByText('close info'));
    wait(3100);
    expect(bar()).toHaveClass('opacity-0');

    // The bar appearing under a mouse that isn't moving is not a hover
    fireEvent.pointerEnter(bar(), { pointerType: 'mouse' });
    wait(3100);
    expect(bar()).toHaveClass('opacity-0');
    // ...nor is it leaving when the bar hides under it
    fireEvent.pointerLeave(bar(), { pointerType: 'mouse' });
    expect(bar()).toHaveClass('opacity-0');
    fireEvent.pointerMove(bar(), { pointerType: 'mouse' });
    wait(10_000);
    expect(bar()).toHaveClass('opacity-100');
    fireEvent.pointerLeave(bar(), { pointerType: 'mouse' });
    wait(3100);
    expect(bar()).toHaveClass('opacity-0');
  });
});

describe('VideoPlayer - keys', () => {
  it('space / k toggle, the arrows seek within the clip, m mutes; form fields and modified keys are left alone', () => {
    renderWithClient(<VideoPlayer src="/v.mp4" name="a.mp4" />);
    const video = document.querySelector('video')!;
    Object.defineProperty(video, 'duration', { configurable: true, value: 125 });
    video.play = vi.fn().mockResolvedValue(undefined);
    video.currentTime = 3;
    fireEvent.keyDown(window, { key: 'ArrowLeft' });
    expect(video.currentTime).toBe(0);
    fireEvent.keyDown(window, { key: 'ArrowRight' });
    expect(video.currentTime).toBe(5);
    video.currentTime = 123;
    fireEvent.keyDown(window, { key: 'ArrowRight' });
    expect(video.currentTime).toBe(125);
    fireEvent.keyDown(window, { key: ' ' });
    fireEvent.keyDown(window, { key: 'K' });
    expect(video.play).toHaveBeenCalledTimes(2);
    fireEvent.keyDown(window, { key: 'M' });
    expect(video.muted).toBe(true);
    fireEvent.keyDown(screen.getByLabelText('Volume'), { key: 'ArrowLeft' });
    expect(video.currentTime).toBe(125);
    // Space on a focused button presses that button, nothing else
    fireEvent.keyDown(screen.getByRole('button', { name: 'Mute' }), { key: ' ' });
    expect(video.play).toHaveBeenCalledTimes(2);
  });
});

describe('VideoPlayer - seek previews', () => {
  it('are asked for once the video has a frame to show, not when the player opens', async () => {
    renderWithClient(<VideoPlayer src="/v.mp4" name="a.mp4" subtitles={{ path: '/a.mp4' }} />);
    await screen.findByTestId('vr-player');
    expect(seekPreviews.requestSeekPreviews).not.toHaveBeenCalled();
    const video = document.querySelector('video')!;
    video.currentTime = 40;
    fireEvent.loadedData(video);
    await waitFor(() => expect(seekPreviews.requestSeekPreviews).toHaveBeenCalledWith({ path: '/a.mp4' }, 40));
  });
});
