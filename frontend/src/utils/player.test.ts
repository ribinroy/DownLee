import { describe, it, expect, vi, afterEach } from 'vitest';
import {
  bufferedEnd, canSetVolume, clampBubble, nearestFrame, previewSize, projectionBadge, rateOptions, seekTo, setVolume,
  subtitleBadge, togglePlay, trapTab,
} from './player';
import { PROJECTIONS } from './vr';

afterEach(() => { document.body.innerHTML = ''; });

const ranges = (...r: [number, number][]) => ({ length: r.length, start: (i: number) => r[i][0], end: (i: number) => r[i][1] });

describe('badges', () => {
  it('shortens every view to something that fits under an icon', () => {
    expect(Object.fromEntries(PROJECTIONS.map(p => [p.value, projectionBadge(p.value)]))).toEqual({
      flat: 'Flat', '180-mono': '180', '180-sbs': '180 SBS', '180-tb': '180 TB', '360-mono': '360', '360-sbs': '360 SBS',
      '360-tb': '360 TB', 'fisheye-mono': 'Fisheye', 'fisheye-sbs': 'Fish SBS', 'fisheye-tb': 'Fish TB',
    });
  });
  it('names a subtitle by its language in two letters, whatever the container used', () => {
    expect(subtitleBadge(null)).toBe('Off');
    expect(subtitleBadge({ lang: 'en' })).toBe('EN');
    expect(subtitleBadge({ lang: 'ger' })).toBe('DE');
    expect(subtitleBadge({ lang: 'fil' })).toBe('FIL');
    expect(subtitleBadge({ lang: null })).toBe('On');
  });
});

describe('the seek preview', () => {
  const frames = [{ at: 150, url: 'a' }, { at: 450, url: 'b' }, { at: 1950, url: 'c' }];
  it('shows the nearest picture, or none while the right one is still being made', () => {
    expect(nearestFrame(frames, 0, 300)?.url).toBe('a');
    expect(nearestFrame(frames, 299, 300)?.url).toBe('a');
    expect(nearestFrame(frames, 301, 300)?.url).toBe('b');
    expect(nearestFrame(frames, 1000, 300)).toBeNull();
    expect(nearestFrame(frames, 5000, 300)).toBeNull();
    expect(nearestFrame([], 10, 300)).toBeNull();
  });
  it('is the size of one eye, inside a fixed box', () => {
    expect(previewSize(16 / 9, 'mono')).toEqual({ width: 192, height: 108 });
    expect(previewSize(undefined, 'mono')).toEqual({ width: 192, height: 108 });
    expect(previewSize(9 / 16, 'mono')).toEqual({ width: 72, height: 128 });
    expect(previewSize(2, 'sbs')).toEqual({ width: 128, height: 128 });
    expect(previewSize(1, 'tb')).toEqual({ width: 192, height: 96 });
  });
  it('stays above the pointer but never past the ends of the bar', () => {
    expect(clampBubble(0, 192, 336)).toBe(96);
    expect(clampBubble(170, 192, 336)).toBe(170);
    expect(clampBubble(336, 192, 336)).toBe(240);
    expect(clampBubble(10, 192, 100)).toBe(50);
  });
});

describe('the element', () => {
  it('buffered means the stretch the playhead is in', () => {
    const r = ranges([0, 20], [100, 160]);
    expect(bufferedEnd(r, 5)).toBe(20);
    expect(bufferedEnd(r, 100)).toBe(160);
    expect(bufferedEnd(r, 50)).toBe(0);
  });
  it('seeks inside the clip, raises the volume out of mute, toggles playback', () => {
    const v = document.createElement('video');
    Object.defineProperty(v, 'duration', { value: 60 });
    seekTo(v, 99); expect(v.currentTime).toBe(60);
    seekTo(v, -4); expect(v.currentTime).toBe(0);
    v.muted = true;
    setVolume(v, 0); expect(v.muted).toBe(true);
    setVolume(v, 0.4); expect(v.muted).toBe(false);
    v.play = vi.fn().mockRejectedValue(new Error('blocked')); v.pause = vi.fn();
    togglePlay(v); expect(v.play).toHaveBeenCalled();
    Object.defineProperty(v, 'paused', { value: false });
    togglePlay(v); expect(v.pause).toHaveBeenCalled();
  });
  it('notices a browser that ignores volume writes (iOS)', () => {
    expect(canSetVolume()).toBe(true);
    const spy = vi.spyOn(HTMLMediaElement.prototype, 'volume', 'get').mockReturnValue(1);
    expect(canSetVolume()).toBe(false);
    spy.mockRestore();
  });
  it('offers an odd speed the element already has', () => {
    expect(rateOptions(1)).toEqual([0.5, 0.75, 1, 1.25, 1.5, 2]);
    expect(rateOptions(1.1)).toEqual([0.5, 0.75, 1, 1.1, 1.25, 1.5, 2]);
  });
});

describe('trapTab', () => {
  const press = (box: HTMLElement, shiftKey = false, key = 'Tab') => {
    const e = { key, shiftKey, preventDefault: vi.fn() };
    trapTab(e, box);
    return e.preventDefault;
  };
  it('wraps at both ends and leaves the middle to the browser', () => {
    document.body.innerHTML = '<div id="box" tabindex="-1"><button id="a"></button><button id="b"></button><button id="c"></button></div>';
    const box = document.getElementById('box')!;
    const [a, b, c] = ['a', 'b', 'c'].map(id => document.getElementById(id)!);
    c.focus(); expect(press(box)).toHaveBeenCalled(); expect(document.activeElement).toBe(a);
    expect(press(box, true)).toHaveBeenCalled(); expect(document.activeElement).toBe(c);
    b.focus(); expect(press(box)).not.toHaveBeenCalled();
    box.focus(); press(box, true); expect(document.activeElement).toBe(c);
    expect(press(box, false, 'x')).not.toHaveBeenCalled();
  });
  it('has nowhere to go in an empty box', () => {
    document.body.innerHTML = '<div id="box"></div>';
    expect(press(document.getElementById('box')!)).toHaveBeenCalled();
  });
});
