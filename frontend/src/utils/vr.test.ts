import { describe, it, expect, beforeEach } from 'vitest';
import {
  detectProjection, splitProjection, wrapSubtitle, recallProjection, rememberProjection,
  fitFlatPlane, detectLens, fisheyeFov, fisheyeUv, isProjection, PROJECTIONS, FISHEYE_FOV,
} from './vr';

describe('detectProjection', () => {
  it('leaves an untagged file flat, whatever its shape', () => {
    expect(detectProjection('Holiday 2024.mp4')).toBe('flat');
    expect(detectProjection('square-clip.mp4', 1)).toBe('flat');
    expect(detectProjection('wide.mkv', 2)).toBe('flat');
    expect(detectProjection('/Movies/Some.Film.2023.1080p.mkv', 16 / 9)).toBe('flat');
  });

  it('reads the common 180° tags', () => {
    expect(detectProjection('Scene_180_sbs.mp4')).toBe('180-sbs');
    expect(detectProjection('Scene_LR_180.mp4')).toBe('180-sbs');
    expect(detectProjection('Scene_180_TB.mp4')).toBe('180-tb');
    expect(detectProjection('Scene.180x180.3dh.mp4')).toBe('180-sbs');
    expect(detectProjection('Scene_180_mono.mp4')).toBe('180-mono');
  });

  it('reads 360° tags and defaults them to mono', () => {
    expect(detectProjection('Tour_360.mp4')).toBe('360-mono');
    expect(detectProjection('Tour_360_TB.mp4')).toBe('360-tb');
    expect(detectProjection('Tour_360_sbs.mp4')).toBe('360-sbs');
  });

  it('lets the aspect ratio settle the layout once the name says VR', () => {
    expect(detectProjection('Scene_180.mp4', 2)).toBe('180-sbs');
    expect(detectProjection('Scene_180.mp4', 1)).toBe('180-mono');
    expect(detectProjection('Scene_VR.mp4', 2)).toBe('180-sbs');
    expect(detectProjection('Scene_VR.mp4', 4)).toBe('360-sbs');
    expect(detectProjection('Tour_360.mp4', 1)).toBe('360-tb');
    expect(detectProjection('Tour_360.mp4', 2)).toBe('360-mono');
  });

  it('does not take a tag out of the middle of a word', () => {
    expect(detectProjection('Album180x.mp4')).toBe('flat');
    expect(detectProjection('Dialrbuddy.mp4')).toBe('flat');
    expect(detectProjection('Clubbing.mp4')).toBe('flat');
  });
});

describe('fisheye', () => {
  it('detects a fisheye lens tag as a fisheye projection', () => {
    expect(detectProjection('Scene_MKX200.mp4')).toBe('fisheye-sbs');
    expect(detectProjection('Scene_MKX220_LR.mkv')).toBe('fisheye-sbs');
    expect(detectProjection('Scene_VRCA220.mp4')).toBe('fisheye-sbs');
    expect(detectProjection('Scene_RF52_TB.mp4')).toBe('fisheye-tb');
    expect(detectProjection('Scene_FISHEYE190_LR.mp4')).toBe('fisheye-sbs');
    expect(detectProjection('Scene_fisheye_mono.mp4')).toBe('fisheye-mono');
    // a lens tag beats a 180 tag next to it
    expect(detectProjection('Scene_180_MKX200.mp4')).toBe('fisheye-sbs');
  });

  it('settles a fisheye layout from the aspect ratio like a 180° one', () => {
    expect(detectProjection('Scene_MKX200.mp4', 2)).toBe('fisheye-sbs');
    expect(detectProjection('Scene_MKX200.mp4', 0.5)).toBe('fisheye-tb');
    expect(detectProjection('Scene_MKX200.mp4', 1)).toBe('fisheye-mono');
  });

  it('does not read a lens out of the middle of a word', () => {
    expect(detectProjection('Fisheyes.mp4')).toBe('flat');
    expect(detectLens('Mkx2000.mp4')).toBeNull();
  });

  it('takes the field of view from the lens, 180° by default', () => {
    expect(detectLens('Scene_MKX200.mp4')).toEqual({ lens: 'MKX200', fov: 200 });
    expect(fisheyeFov('Scene_MKX200.mp4')).toBe(200);
    expect(fisheyeFov('Scene_MKX220.mp4')).toBe(220);
    expect(fisheyeFov('/a/b/Scene_VRCA220_LR.mp4')).toBe(220);
    expect(fisheyeFov('Scene_RF52.mp4')).toBe(190);
    expect(fisheyeFov('Scene_FISHEYE190.mp4')).toBe(190);
    expect(fisheyeFov('Scene_FISHEYE.mp4')).toBe(180);
    expect(fisheyeFov('Scene_180_sbs.mp4')).toBe(FISHEYE_FOV);
    expect(FISHEYE_FOV).toBe(180);
  });

  it('lists the fisheye projections for the picker', () => {
    const labels = Object.fromEntries(PROJECTIONS.map(p => [p.value, p.label]));
    expect(labels['fisheye-mono']).toBe('Fisheye mono');
    expect(labels['fisheye-sbs']).toBe('Fisheye side by side');
    expect(labels['fisheye-tb']).toBe('Fisheye top/bottom');
    expect(isProjection('fisheye-sbs')).toBe(true);
    expect(isProjection('fisheye-360')).toBe(false);
    expect(splitProjection('fisheye-tb')).toEqual({ layout: 'fisheye', stereo: 'tb' });
  });

  it('remembers a fisheye pick', () => {
    localStorage.clear();
    rememberProjection('f.mp4', 'fisheye-mono');
    expect(recallProjection('f.mp4')).toBe('fisheye-mono');
  });

  it('maps directions onto the lens circle equidistantly', () => {
    const close = ([u, v]: [number, number], [eu, ev]: [number, number]) => {
      expect(u).toBeCloseTo(eu, 6);
      expect(v).toBeCloseTo(ev, 6);
    };
    // straight ahead is the centre
    close(fisheyeUv(0, 0, -1, 180), [0.5, 0.5]);
    close(fisheyeUv(0, 0, -7, 200), [0.5, 0.5]);
    // 90° right/up/left/down on a 180° lens: the circle's edge
    close(fisheyeUv(1, 0, 0, 180), [1, 0.5]);
    close(fisheyeUv(0, 1, 0, 180), [0.5, 1]);
    close(fisheyeUv(-1, 0, 0, 180), [0, 0.5]);
    close(fisheyeUv(0, -1, 0, 180), [0.5, 0]);
    // 45° right: halfway to the edge (radius 0.25)
    close(fisheyeUv(1, 0, -1, 180), [0.75, 0.5]);
    // the same 90° on a 200° lens sits inside the circle: 90/100 * 0.5
    close(fisheyeUv(1, 0, 0, 200), [0.95, 0.5]);
    // 100° off-axis on a 200° lens reaches the edge, along the azimuth
    const t = (100 * Math.PI) / 180;
    const d = Math.SQRT1_2;
    close(fisheyeUv(Math.sin(t) * d, Math.sin(t) * d, -Math.cos(t), 200), [0.5 + 0.5 * d, 0.5 + 0.5 * d]);
  });
});

describe('splitProjection', () => {
  it('splits layout and stereo', () => {
    expect(splitProjection('flat')).toEqual({ layout: 'flat', stereo: 'mono' });
    expect(splitProjection('180-sbs')).toEqual({ layout: '180', stereo: 'sbs' });
    expect(splitProjection('360-tb')).toEqual({ layout: '360', stereo: 'tb' });
  });
});

describe('remembered projection', () => {
  beforeEach(() => localStorage.clear());

  it('round-trips a manual pick per filename and forgets on null', () => {
    expect(recallProjection('a.mp4')).toBeNull();
    rememberProjection('a.mp4', '180-tb');
    expect(recallProjection('a.mp4')).toBe('180-tb');
    expect(recallProjection('b.mp4')).toBeNull();
    rememberProjection('a.mp4', null);
    expect(recallProjection('a.mp4')).toBeNull();
  });

  it('ignores a stored value that is not a projection', () => {
    localStorage.setItem('downlee:projection:a.mp4', 'bogus');
    expect(recallProjection('a.mp4')).toBeNull();
  });
});

describe('fitFlatPlane', () => {
  // 90° fov at distance 1 sees exactly 2 units top to bottom.
  it('fills the height for a video narrower than the view', () => {
    const { width, height } = fitFlatPlane(90, 1, 16 / 9, 4 / 3);
    expect(height).toBeCloseTo(2);
    expect(width).toBeCloseTo(2 * (4 / 3));
  });

  it('fills the width for a video wider than the view', () => {
    const { width, height } = fitFlatPlane(90, 1, 1, 16 / 9);
    expect(width).toBeCloseTo(2);
    expect(height).toBeCloseTo(2 / (16 / 9));
  });

  it('assumes 16:9 before the video reports its size', () => {
    expect(fitFlatPlane(90, 1, 16 / 9, 0)).toEqual({ width: expect.closeTo(2 * (16 / 9), 5), height: expect.closeTo(2, 5) });
  });
});

describe('wrapSubtitle', () => {
  it('keeps explicit line breaks and wraps long ones', () => {
    expect(wrapSubtitle('one\ntwo')).toEqual(['one', 'two']);
    const long = 'the quick brown fox jumps over the lazy dog again and again and again';
    const lines = wrapSubtitle(long, 20);
    expect(lines.every(l => l.length <= 20)).toBe(true);
    expect(lines.join(' ')).toBe(long);
  });

  it('drops blank lines and collapses whitespace', () => {
    expect(wrapSubtitle('  a   b \n\n  \n c ')).toEqual(['a b', 'c']);
    expect(wrapSubtitle('')).toEqual([]);
  });
});
