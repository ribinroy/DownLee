import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { VRVideoPlayer, VOLUME_SWIPE } from './VRVideoPlayer';
import type { GyroControl } from './player/PlayerControls';
import { rotate } from '../utils/gyro';
import { notify } from '../lib/notify';

vi.mock('../lib/notify', () => ({ notify: vi.fn() }));

// jsdom has no WebGL. three.js is replaced by stubs that only record what the
// player does to them - which geometry it builds, on which layer, what it
// disposes - so the tests are about the player's decisions, not rendering.
interface Vec { x: number; y: number; z: number; set: (x: number, y: number, z: number) => void }
interface Obj { children: Obj[]; layers: { mask: number }; position: Vec; scale: Vec; visible: boolean; add: (o: Obj) => void; remove: (o: Obj) => void }
interface Geometry { params?: { radius: number; phiStart: number; phiLength: number }; attributes?: { uv: { array: Float32Array; count: number; needsUpdate: boolean } }; width?: number; height?: number; scale: ReturnType<typeof vi.fn>; dispose: ReturnType<typeof vi.fn> }
interface Material { map: unknown; dispose: ReturnType<typeof vi.fn> }
interface MeshObj extends Obj { geometry: Geometry; material: Material }
interface Renderer {
  domElement: HTMLCanvasElement; loop: (() => void) | null;
  setSize: ReturnType<typeof vi.fn>; setPixelRatio: ReturnType<typeof vi.fn>; render: ReturnType<typeof vi.fn>; dispose: ReturnType<typeof vi.fn>;
  xr: { enabled: boolean; isPresenting: boolean; session: unknown; getSession: () => unknown; setSession: ReturnType<typeof vi.fn> };
}
interface Controls { update: ReturnType<typeof vi.fn>; dispose: ReturnType<typeof vi.fn>; saveState: ReturnType<typeof vi.fn>; reset: ReturnType<typeof vi.fn>; enabled: boolean; enableZoom: boolean; enablePan: boolean }
interface Texture { needsUpdate: boolean; dispose: ReturnType<typeof vi.fn> }

const made = vi.hoisted(() => ({
  renderers: [] as unknown[], scenes: [] as unknown[], controls: [] as unknown[], videoTextures: [] as unknown[], canvasTextures: [] as unknown[],
}));

vi.mock('three', () => {
  class Layers { mask = 1; enable(l: number) { this.mask |= 1 << l; } set(l: number) { this.mask = 1 << l; } }
  class Vector3 { x = 0; y = 0; z = 0; set(x: number, y: number, z: number) { this.x = x; this.y = y; this.z = z; } }
  class Object3D {
    children: Object3D[] = []; layers = new Layers(); position = new Vector3(); scale = new Vector3(); visible = true; renderOrder = 0;
    add(o: Object3D) { this.children.push(o); }
    remove(o: Object3D) { this.children = this.children.filter(c => c !== o); }
  }
  class Scene extends Object3D { constructor() { super(); made.scenes.push(this); } }
  class PerspectiveCamera extends Object3D {
    quaternion = { x: 0, y: 0, z: 0, w: 1, set(x: number, y: number, z: number, w: number) { Object.assign(this, { x, y, z, w }); } };
    updateProjectionMatrix = vi.fn();
    fov: number; aspect: number; near: number; far: number;
    constructor(fov: number, aspect: number, near: number, far: number) {
      super();
      this.fov = fov; this.aspect = aspect; this.near = near; this.far = far;
    }
  }
  class BufferAttribute {
    needsUpdate = false;
    array: Float32Array; itemSize: number;
    constructor(array: Float32Array, itemSize: number) { this.array = array; this.itemSize = itemSize; }
    get count() { return this.array.length / this.itemSize; }
    getX(i: number) { return this.array[i * this.itemSize]; }
    setX(i: number, v: number) { this.array[i * this.itemSize] = v; }
    getY(i: number) { return this.array[i * this.itemSize + 1]; }
    setY(i: number, v: number) { this.array[i * this.itemSize + 1] = v; }
  }
  class SphereGeometry {
    params: { radius: number; phiStart: number; phiLength: number };
    attributes: { uv: BufferAttribute };
    scale = vi.fn(); dispose = vi.fn();
    constructor(radius: number, _w: number, _h: number, phiStart: number, phiLength: number) {
      this.params = { radius, phiStart, phiLength };
      // Four corners of the frame: (0,0) (1,0) (0,1) (1,1)
      this.attributes = { uv: new BufferAttribute(new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), 2) };
    }
  }
  class PlaneGeometry { dispose = vi.fn(); width: number; height: number; constructor(width: number, height: number) { this.width = width; this.height = height; } }
  class MeshBasicMaterial { map: unknown; transparent = false; depthTest = true; dispose = vi.fn(); constructor(p: Record<string, unknown>) { Object.assign(this, p); } }
  class Mesh extends Object3D { geometry: unknown; material: unknown; constructor(geometry: unknown, material: unknown) { super(); this.geometry = geometry; this.material = material; } }
  class VideoTexture { minFilter: unknown; magFilter: unknown; colorSpace: unknown; dispose = vi.fn(); video: HTMLVideoElement; constructor(video: HTMLVideoElement) { this.video = video; made.videoTextures.push(this); } }
  class CanvasTexture { needsUpdate = false; colorSpace: unknown; dispose = vi.fn(); canvas: HTMLCanvasElement; constructor(canvas: HTMLCanvasElement) { this.canvas = canvas; made.canvasTextures.push(this); } }
  class WebGLRenderer {
    domElement = document.createElement('canvas');
    loop: (() => void) | null = null;
    setSize = vi.fn(); setPixelRatio = vi.fn(); render = vi.fn(); dispose = vi.fn();
    xr = {
      enabled: false, isPresenting: false, session: null as unknown,
      getSession() { return this.session; },
      setSession: vi.fn(async function (this: { session: unknown }, s: unknown) { this.session = s; }),
    };
    constructor() { made.renderers.push(this); }
    setAnimationLoop(fn: (() => void) | null) { this.loop = fn; }
  }
  return {
    Scene, PerspectiveCamera, WebGLRenderer, VideoTexture, CanvasTexture, MeshBasicMaterial, Mesh,
    PlaneGeometry, SphereGeometry, BufferAttribute, LinearFilter: 1006, SRGBColorSpace: 'srgb',
  };
});
vi.mock('three/addons/controls/OrbitControls.js', () => ({
  OrbitControls: class {
    enabled = true; enableZoom = true; enablePan = true; rotateSpeed = 1; target = { set: vi.fn() };
    update = vi.fn(); dispose = vi.fn(); saveState = vi.fn(); reset = vi.fn();
    camera: unknown; dom: unknown;
    constructor(camera: unknown, dom: unknown) { this.camera = camera; this.dom = dom; made.controls.push(this); }
  },
}));

const last = <T,>(list: unknown[]) => list[list.length - 1] as T;
const renderer = () => last<Renderer>(made.renderers);
const scene = () => last<Obj>(made.scenes);
const camera = () => scene().children.find(c => 'updateProjectionMatrix' in c)!;
const subPlane = () => camera().children[0] as MeshObj;
const spheres = () => scene().children.filter((c): c is MeshObj => 'geometry' in c && !!(c as MeshObj).geometry.params);
const flatPlane = () => scene().children.find((c): c is MeshObj => 'geometry' in c && !(c as MeshObj).geometry.params) ?? null;
const controls = () => last<Controls>(made.controls);
const uvs = (m: MeshObj, axis: 'x' | 'y') => {
  const a = m.geometry.attributes!.uv.array;
  return Array.from({ length: a.length / 2 }, (_, i) => a[i * 2 + (axis === 'x' ? 0 : 1)]);
};

function makeVideo(duration = 125) {
  const video = document.createElement('video');
  Object.defineProperty(video, 'duration', { configurable: true, get: () => duration });
  video.play = vi.fn().mockResolvedValue(undefined);
  video.pause = vi.fn(() => { Object.defineProperty(video, 'paused', { configurable: true, value: true }); });
  return video;
}

type Props = Partial<Parameters<typeof VRVideoPlayer>[0]>;
function renderPlayer(over: Props = {}) {
  const video = over.video ?? makeVideo();
  const props = { video, projection: '180-sbs' as const, subtitle: '', ...over };
  const view = render(<VRVideoPlayer {...props} />);
  return { ...view, video, props };
}

let ctx: { clearRect: ReturnType<typeof vi.fn>; strokeText: ReturnType<typeof vi.fn>; fillText: ReturnType<typeof vi.fn>; measureText: ReturnType<typeof vi.fn>; font: string; lineWidth: number };

beforeEach(() => {
  made.renderers.length = 0; made.scenes.length = 0; made.controls.length = 0; made.videoTextures.length = 0; made.canvasTextures.length = 0;
  ctx = { clearRect: vi.fn(), strokeText: vi.fn(), fillText: vi.fn(), measureText: vi.fn(() => ({ width: 500 })), font: '', lineWidth: 0 };
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx as never);
});
afterEach(() => {
  delete (navigator as { xr?: unknown }).xr;
});

// The picture is 300 x 200 at the origin: thirds at 100 and 200, the volume
// swipe's range (half the height) 100 px. jsdom lays nothing out, so the box
// is stubbed.
const sizedPicture = () => {
  const picture = screen.getByTestId('picture');
  vi.spyOn(picture, 'getBoundingClientRect').mockReturnValue({
    left: 0, top: 0, right: 300, bottom: 200, width: 300, height: 200, x: 0, y: 0, toJSON: () => ({}),
  });
  return picture;
};
const tap = (el: Element, x: number, y: number) => {
  fireEvent.pointerDown(el, { pointerId: 1, clientX: x, clientY: y });
  fireEvent.pointerUp(el, { pointerId: 1, clientX: x, clientY: y });
};

const stubXr = (supported: boolean) => {
  const listeners: Record<string, () => void> = {};
  const session = { addEventListener: (t: string, f: () => void) => { listeners[t] = f; }, end: vi.fn().mockResolvedValue(undefined) };
  const xr = { isSessionSupported: vi.fn().mockResolvedValue(supported), requestSession: vi.fn().mockResolvedValue(session) };
  Object.defineProperty(navigator, 'xr', { configurable: true, value: xr });
  return { xr, session, listeners };
};

describe('VRVideoPlayer - the scene', () => {
  it('puts the renderer\'s canvas in the box, wires the video in as a texture and runs the frame loop', () => {
    const { container, video } = renderPlayer();
    const r = renderer();
    expect(container.querySelector('.cursor-grab canvas')).toBe(r.domElement);
    expect(r.xr.enabled).toBe(true);
    expect(r.setSize).toHaveBeenCalledTimes(1);
    expect(r.setPixelRatio).toHaveBeenCalledWith(Math.min(window.devicePixelRatio, 2));
    expect((last<{ video: HTMLVideoElement }>(made.videoTextures)).video).toBe(video);
    // The desktop camera shows the left eye
    expect(camera().layers.mask & (1 << 1)).toBeTruthy();
    // Outside a headset session the loop drives the drag controls
    const c = controls();
    expect(c.enableZoom).toBe(false);
    expect(c.enablePan).toBe(false);
    expect(c.saveState).toHaveBeenCalledTimes(1);     // the straight-ahead pose, for a later flat plane
    act(() => { r.loop!(); });
    expect(c.update).toHaveBeenCalledTimes(1);
    expect(r.render).toHaveBeenCalledWith(scene(), camera());
    r.xr.isPresenting = true;
    act(() => { r.loop!(); });
    expect(c.update).toHaveBeenCalledTimes(1);
    expect(r.render).toHaveBeenCalledTimes(2);
  });

  it('a stereo side-by-side file is two half-spheres, one per eye layer, each on its half of the frame', () => {
    renderPlayer({ projection: '180-sbs' });
    const [left, right] = spheres();
    expect(spheres()).toHaveLength(2);
    expect(left.layers.mask).toBe(1 << 1);
    expect(right.layers.mask).toBe(1 << 2);
    for (const m of [left, right]) {
      expect(m.geometry.params!.phiLength).toBeCloseTo(Math.PI);
      expect(m.geometry.params!.phiStart).toBeCloseTo(Math.PI);     // 1.5π - π/2: the middle of the frame straight ahead
      expect(m.geometry.scale).toHaveBeenCalledWith(-1, 1, 1);       // inverted, texture facing inward
      expect(m.geometry.attributes!.uv.needsUpdate).toBe(true);
      expect(m.material.map).toBe(last(made.videoTextures));
    }
    expect(uvs(left, 'x')).toEqual([0, 0.5, 0, 0.5]);
    expect(uvs(right, 'x')).toEqual([0.5, 1, 0.5, 1]);
    expect(uvs(left, 'y')).toEqual([0, 0, 1, 1]);                   // untouched
  });

  it('top/bottom puts the left eye on the top half; mono is one full sphere on the shared layer', () => {
    const { rerender, props } = renderPlayer({ projection: '360-tb' });
    const [left, right] = spheres();
    expect(left.geometry.params!.phiLength).toBeCloseTo(Math.PI * 2);
    expect(left.geometry.params!.phiStart).toBeCloseTo(Math.PI / 2);
    expect(uvs(left, 'y')).toEqual([0.5, 0.5, 1, 1]);
    expect(uvs(right, 'y')).toEqual([0, 0, 0.5, 0.5]);
    expect(uvs(left, 'x')).toEqual([0, 1, 0, 1]);

    rerender(<VRVideoPlayer {...props} projection="180-mono" />);
    const [mono] = spheres();
    expect(spheres()).toHaveLength(1);
    expect(mono.layers.mask).toBe(1);
    expect(mono.geometry.params!.phiLength).toBeCloseTo(Math.PI);
    expect(mono.geometry.attributes!.uv.needsUpdate).toBe(false);
    expect(uvs(mono, 'x')).toEqual([0, 1, 0, 1]);
    // The old pair was taken down and freed
    expect(left.geometry.dispose).toHaveBeenCalledTimes(1);
    expect(right.material.dispose).toHaveBeenCalledTimes(1);
    expect(scene().children).not.toContain(left);
  });

  it('a flat video is a plane straight ahead, fitted to the view, with the camera pinned', () => {
    const video = makeVideo();
    const { container, rerender, props } = renderPlayer({ video, projection: 'flat' });
    expect(spheres()).toHaveLength(0);
    const plane = flatPlane()!;
    expect(plane.geometry.width).toBe(1);
    expect(plane.position.z).toBe(-30);
    expect(plane.layers.mask).toBe(1);
    expect(controls().reset).toHaveBeenCalledTimes(1);
    expect(controls().enabled).toBe(false);
    expect(container.querySelector('.cursor-grab')).toBeNull();
    // Sized for 16:9 until the metadata says otherwise, then refitted
    const before = { x: plane.scale.x, y: plane.scale.y };
    expect(before.x / before.y).toBeCloseTo(16 / 9);
    Object.defineProperty(video, 'videoWidth', { configurable: true, value: 1000 });
    Object.defineProperty(video, 'videoHeight', { configurable: true, value: 500 });
    fireEvent(video, new Event('loadedmetadata'));
    expect(plane.scale.x / plane.scale.y).toBeCloseTo(2);
    expect(plane.scale.z).toBe(1);
    // The loop skips the drag controls while they are off
    act(() => { renderer().loop!(); });
    expect(controls().update).not.toHaveBeenCalled();
    // Back to a sphere: the plane goes, the controls come back
    rerender(<VRVideoPlayer {...props} projection="360-mono" />);
    expect(flatPlane()).toBeNull();
    expect(plane.geometry.dispose).toHaveBeenCalledTimes(1);
    expect(controls().enabled).toBe(true);
    expect(spheres()).toHaveLength(1);
    expect(container.querySelector('.cursor-grab')).not.toBeNull();
  });

  it('a new video element rebuilds the whole scene', () => {
    const { rerender, props } = renderPlayer();
    const first = renderer();
    rerender(<VRVideoPlayer {...props} video={makeVideo()} />);
    expect(made.renderers).toHaveLength(2);
    expect(first.dispose).toHaveBeenCalledTimes(1);
    expect(first.loop).toBeNull();
    expect(renderer()).not.toBe(first);
    // The spheres are built into the new scene, not left behind with the old one
    expect(spheres()).toHaveLength(2);
    expect(spheres()[0].material.map).toBe(last(made.videoTextures));
  });

  it('unmounting frees everything and ends a headset session that is still open', () => {
    const { unmount, container } = renderPlayer();
    const r = renderer();
    const end = vi.fn().mockResolvedValue(undefined);
    r.xr.session = { end };
    const [left, right] = spheres();
    const c = controls();
    unmount();
    expect(r.loop).toBeNull();
    expect(end).toHaveBeenCalledTimes(1);
    expect(c.dispose).toHaveBeenCalledTimes(1);
    expect(left.geometry.dispose).toHaveBeenCalledTimes(1);
    expect(right.material.dispose).toHaveBeenCalledTimes(1);
    expect(subPlane().geometry.dispose).toHaveBeenCalledTimes(1);
    expect(last<Texture>(made.videoTextures).dispose).toHaveBeenCalledTimes(1);
    expect(last<Texture>(made.canvasTextures).dispose).toHaveBeenCalledTimes(1);
    expect(r.dispose).toHaveBeenCalledTimes(1);
    expect(container.querySelector('canvas')).toBeNull();
  });
});

describe('VRVideoPlayer - subtitles on a plane', () => {
  it('the plane is hidden without a cue and drawn in front of the camera with one', () => {
    const { rerender, props } = renderPlayer();
    const plane = subPlane();
    expect(plane.visible).toBe(false);
    expect(plane.position.z).toBe(-20);
    rerender(<VRVideoPlayer {...props} subtitle="  Hello there  " />);
    expect(plane.visible).toBe(true);
    expect(ctx.clearRect).toHaveBeenCalledWith(0, 0, 1024, 320);
    expect(ctx.strokeText).toHaveBeenCalledWith('Hello there', 512, 160);
    expect(ctx.fillText).toHaveBeenCalledWith('Hello there', 512, 160);
    expect(ctx.font).toContain('52px');
    expect(last<Texture>(made.canvasTextures).needsUpdate).toBe(true);
    rerender(<VRVideoPlayer {...props} subtitle="" />);
    expect(plane.visible).toBe(false);
    expect(ctx.fillText).toHaveBeenCalledTimes(1);
  });

  it('a long cue is wrapped onto several lines, smaller past three', () => {
    const { rerender, props } = renderPlayer();
    rerender(<VRVideoPlayer {...props} subtitle={'word '.repeat(40).trim()} />);
    const lines = ctx.fillText.mock.calls.map(c => c[0] as string);
    expect(lines.length).toBeGreaterThan(3);
    expect(lines.every(l => l.length <= 42)).toBe(true);
    expect(ctx.font).toContain('40px');
    const ys = ctx.fillText.mock.calls.map(c => c[2] as number);
    expect(ys[1] - ys[0]).toBeCloseTo(50);     // 40px * 1.25
  });

  it('a line wider than the canvas is drawn smaller rather than cut off', () => {
    ctx.measureText.mockReturnValue({ width: 1968 });     // twice the room there is
    const { rerender, props } = renderPlayer();
    rerender(<VRVideoPlayer {...props} subtitle="A very wide line" />);
    expect(ctx.font).toContain('26px');
  });

  it('shrinks to a portrait phone and lifts off the controls in a short view', () => {
    const size = (w: number, h: number) => {
      vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(w);
      vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(h);
    };
    size(360, 740);
    const { rerender, props, unmount } = renderPlayer({ raiseSubtitle: true });
    // 2 * 20 * tan(37.5°) * 360/740 = 14.9 units across, for an 18.6 plane
    expect(subPlane().scale.x).toBeCloseTo(0.77, 2);
    expect(subPlane().position.y).toBe(-6.5);
    rerender(<VRVideoPlayer {...props} raiseSubtitle={false} />);
    unmount();
    size(740, 360);
    const wide = renderPlayer({ raiseSubtitle: true });
    expect(subPlane().scale.x).toBe(1);
    expect(subPlane().position.y).toBe(-5.3);
    wide.rerender(<VRVideoPlayer {...wide.props} raiseSubtitle={false} />);
    expect(subPlane().position.y).toBe(-6.5);
  });

  it('survives a canvas without a 2d context', () => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
    const { rerender, props } = renderPlayer();
    rerender(<VRVideoPlayer {...props} subtitle="x" />);
    expect(subPlane().visible).toBe(true);
  });
});

describe('VRVideoPlayer - gestures on the picture', () => {
  it('a double tap in the middle of the picture toggles playback', () => {
    const { video } = renderPlayer();
    const picture = sizedPicture();
    tap(picture, 150, 100);
    expect(video.play).not.toHaveBeenCalled();   // one tap never plays or pauses
    tap(picture, 150, 100);
    expect(video.play).toHaveBeenCalledTimes(1);
  });

  describe('a single tap', () => {
    const touch = (el: Element, x: number, y: number, pointerType = 'touch', toX = x) => {
      fireEvent.pointerDown(el, { pointerId: 1, pointerType, clientX: x, clientY: y });
      if (toX !== x) fireEvent.pointerMove(el, { pointerId: 1, pointerType, clientX: toX, clientY: y });
      fireEvent.pointerUp(el, { pointerId: 1, pointerType, clientX: toX, clientY: y });
    };
    beforeEach(() => { vi.useFakeTimers(); });
    afterEach(() => { vi.useRealTimers(); });

    it('by touch is reported once no second tap follows', () => {
      const onTap = vi.fn();
      const { video } = renderPlayer({ onTap });
      const picture = sizedPicture();
      touch(picture, 150, 100);
      expect(onTap).not.toHaveBeenCalled();
      act(() => { vi.advanceTimersByTime(300); });
      expect(onTap).toHaveBeenCalledTimes(1);
      touch(picture, 280, 100); touch(picture, 280, 100);     // a double tap seeks instead
      act(() => { vi.advanceTimersByTime(1000); });
      expect(onTap).toHaveBeenCalledTimes(1);
      expect(video.currentTime).toBe(5);
    });

    it('is not a mouse click, a drag round the sphere, or a tap the player closed on', () => {
      const onTap = vi.fn();
      const { unmount } = renderPlayer({ onTap });
      const picture = sizedPicture();
      touch(picture, 150, 100, 'mouse');
      act(() => { vi.advanceTimersByTime(1000); });
      touch(picture, 150, 100, 'touch', 220);
      act(() => { vi.advanceTimersByTime(1000); });
      touch(picture, 150, 100);
      unmount();
      act(() => { vi.advanceTimersByTime(1000); });
      expect(onTap).not.toHaveBeenCalled();
    });
  });

  it('a double tap on the right third seeks forward, on the left third back, and says so where it happened', () => {
    const { video } = renderPlayer();
    video.currentTime = 50;
    const picture = sizedPicture();
    tap(picture, 280, 100); tap(picture, 282, 101);
    expect(video.currentTime).toBe(55);
    expect(screen.getByRole('status')).toHaveTextContent('+5 s');
    expect(screen.getByRole('status')).toHaveClass('right-0');
    tap(picture, 20, 100); tap(picture, 20, 100);
    expect(video.currentTime).toBe(50);
    expect(screen.getByRole('status')).toHaveTextContent('−5 s');
    expect(screen.getByRole('status')).toHaveClass('left-0');
    // Never past the ends
    video.currentTime = 123;
    tap(picture, 280, 100); tap(picture, 280, 100);
    expect(video.currentTime).toBe(125);
    video.currentTime = 2;
    tap(picture, 20, 100); tap(picture, 20, 100);
    expect(video.currentTime).toBe(0);
    expect(video.play).not.toHaveBeenCalled();
  });

  it('the label goes away on its own', () => {
    vi.useFakeTimers();
    try {
      renderPlayer();
      const picture = sizedPicture();
      tap(picture, 280, 100); tap(picture, 280, 100);
      expect(screen.getByRole('status')).toBeInTheDocument();
      act(() => { vi.advanceTimersByTime(800); });
      expect(screen.queryByRole('status')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it.skipIf(!VOLUME_SWIPE)('a vertical swipe on the right side sets the volume, taking the touch from the drag controls until it ends', () => {
    const { video } = renderPlayer();
    video.volume = 0.5;
    video.muted = true;
    const picture = sizedPicture();
    fireEvent.pointerDown(picture, { pointerId: 1, clientX: 280, clientY: 150 });
    fireEvent.pointerMove(picture, { pointerId: 1, clientX: 280, clientY: 145 });
    expect(controls().enabled).toBe(true);        // not far enough to be a swipe yet
    expect(video.volume).toBe(0.5);
    fireEvent.pointerMove(picture, { pointerId: 1, clientX: 281, clientY: 100 });
    expect(controls().enabled).toBe(false);
    expect(video.volume).toBeCloseTo(1);           // 50 px up over a 100 px range (half of 200)
    expect(video.muted).toBe(false);               // raising the volume is a wish to hear it
    expect(screen.getByRole('status')).toHaveTextContent('Volume 100%');
    fireEvent.pointerMove(picture, { pointerId: 1, clientX: 281, clientY: 175 });
    expect(video.volume).toBeCloseTo(0.25);
    fireEvent.pointerUp(picture, { pointerId: 1, clientX: 281, clientY: 175 });
    expect(controls().enabled).toBe(true);
    // The swipe was not a tap
    tap(picture, 281, 175);
    expect(video.play).not.toHaveBeenCalled();
  });

  it.skipIf(VOLUME_SWIPE)('with the volume swipe switched off, a vertical drag on the right side leaves the volume alone', () => {
    const { video } = renderPlayer();
    video.volume = 0.5;
    const picture = sizedPicture();
    fireEvent.pointerDown(picture, { pointerId: 1, clientX: 280, clientY: 150 });
    fireEvent.pointerMove(picture, { pointerId: 1, clientX: 281, clientY: 100 });
    expect(controls().enabled).toBe(true);
    fireEvent.pointerUp(picture, { pointerId: 1, clientX: 281, clientY: 100 });
    expect(video.volume).toBe(0.5);
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('a horizontal drag on the right side, or a vertical one elsewhere, is left to the drag controls', () => {
    const { video } = renderPlayer();
    video.volume = 0.5;
    const picture = sizedPicture();
    fireEvent.pointerDown(picture, { pointerId: 1, clientX: 280, clientY: 150 });
    fireEvent.pointerMove(picture, { pointerId: 1, clientX: 200, clientY: 155 });
    fireEvent.pointerMove(picture, { pointerId: 1, clientX: 200, clientY: 50 });   // turning vertical later changes nothing
    fireEvent.pointerUp(picture, { pointerId: 1, clientX: 200, clientY: 50 });
    fireEvent.pointerDown(picture, { pointerId: 1, clientX: 150, clientY: 150 });
    fireEvent.pointerMove(picture, { pointerId: 1, clientX: 150, clientY: 50 });
    fireEvent.pointerUp(picture, { pointerId: 1, clientX: 150, clientY: 50 });
    expect(controls().enabled).toBe(true);
    expect(video.volume).toBe(0.5);
    expect(screen.queryByRole('status')).toBeNull();
  });

  it.skipIf(!VOLUME_SWIPE)('on a flat video the volume swipe works the same and the drag controls stay off', () => {
    const { video } = renderPlayer({ projection: 'flat' });
    video.volume = 0.5;
    const picture = sizedPicture();
    fireEvent.pointerDown(picture, { pointerId: 1, clientX: 280, clientY: 150 });
    fireEvent.pointerMove(picture, { pointerId: 1, clientX: 280, clientY: 100 });
    fireEvent.pointerUp(picture, { pointerId: 1, clientX: 280, clientY: 100 });
    expect(video.volume).toBeCloseTo(1);
    expect(controls().enabled).toBe(false);
  });

  it('the wheel zooms a VR video by narrowing the view, within limits, and does nothing on a flat one', () => {
    const { rerender, props } = renderPlayer();
    const picture = sizedPicture();
    const cam = camera() as unknown as { fov: number; updateProjectionMatrix: ReturnType<typeof vi.fn> };
    expect(cam.fov).toBe(75);
    fireEvent.wheel(picture, { deltaY: -100 });
    expect(cam.fov).toBe(70);
    expect(cam.updateProjectionMatrix).toHaveBeenCalled();
    expect(screen.getByRole('status')).toHaveTextContent('Zoom 1.1×');
    for (let i = 0; i < 20; i++) fireEvent.wheel(picture, { deltaY: -100 });
    expect(cam.fov).toBe(30);
    for (let i = 0; i < 40; i++) fireEvent.wheel(picture, { deltaY: 100 });
    expect(cam.fov).toBe(110);
    // Flat resets the view and ignores the wheel
    rerender(<VRVideoPlayer {...props} projection="flat" />);
    expect(cam.fov).toBe(75);
    fireEvent.wheel(picture, { deltaY: -100 });
    expect(cam.fov).toBe(75);
  });

  it('a pinch zooms too: fingers apart narrows the view, together widens it; a third finger is ignored', () => {
    const { video } = renderPlayer();
    const picture = sizedPicture();
    const cam = camera() as unknown as { fov: number };
    fireEvent.pointerDown(picture, { pointerId: 1, clientX: 100, clientY: 100 });
    fireEvent.pointerDown(picture, { pointerId: 2, clientX: 200, clientY: 100 });
    fireEvent.pointerMove(picture, { pointerId: 2, clientX: 300, clientY: 100 });
    expect(cam.fov).toBe(37.5);
    fireEvent.pointerMove(picture, { pointerId: 2, clientX: 150, clientY: 100 });
    expect(cam.fov).toBe(110);
    fireEvent.pointerDown(picture, { pointerId: 3, clientX: 150, clientY: 150 });
    fireEvent.pointerMove(picture, { pointerId: 3, clientX: 150, clientY: 10 });
    expect(cam.fov).toBe(110);
    fireEvent.pointerUp(picture, { pointerId: 3, clientX: 150, clientY: 10 });
    fireEvent.pointerUp(picture, { pointerId: 2, clientX: 150, clientY: 100 });
    fireEvent.pointerUp(picture, { pointerId: 1, clientX: 100, clientY: 100 });
    // None of that was a tap, and the volume was never touched
    expect(video.play).not.toHaveBeenCalled();
    expect(video.volume).toBe(1);
  });

  it('a cancelled pointer ends the gesture without a tap', () => {
    const { video } = renderPlayer();
    const picture = sizedPicture();
    fireEvent.pointerDown(picture, { pointerId: 1, clientX: 150, clientY: 100 });
    fireEvent.pointerCancel(picture, { pointerId: 1, clientX: 150, clientY: 100 });
    tap(picture, 150, 100);
    expect(video.play).not.toHaveBeenCalled();
  });
});

describe('VRVideoPlayer - the headset', () => {
  type Xr = { active: boolean; toggle: () => void } | null;
  const renderXr = () => {
    const seen: Xr[] = [];
    return { seen, now: () => seen[seen.length - 1], ...renderPlayer({ onXr: x => { seen.push(x); } }) };
  };
  const settle = () => act(async () => { await Promise.resolve(); });

  it('offers no headset without WebXR, or when immersive VR is not supported', async () => {
    const plain = renderXr();
    await settle();
    expect(plain.now()).toBeNull();
    const { xr } = stubXr(false);
    const refused = renderXr();
    await settle();
    expect(xr.isSessionSupported).toHaveBeenCalledWith('immersive-vr');
    expect(refused.now()).toBeNull();
  });

  it('enters a session on the renderer, starts playback, and leaves it again', async () => {
    const { xr, session, listeners } = stubXr(true);
    const { video, now } = renderXr();
    await settle();
    expect(now()).toMatchObject({ active: false });
    await act(async () => { now()!.toggle(); });
    expect(xr.requestSession).toHaveBeenCalledWith('immersive-vr', { optionalFeatures: ['local-floor', 'bounded-floor'] });
    expect(renderer().xr.setSession).toHaveBeenCalledWith(session);
    expect(video.play).toHaveBeenCalledTimes(1);
    expect(now()).toMatchObject({ active: true });
    act(() => { now()!.toggle(); });
    expect(session.end).toHaveBeenCalledTimes(1);
    act(() => { listeners.end(); });
    expect(now()).toMatchObject({ active: false });
  });

  it('a refused session is logged and changes nothing', async () => {
    const { xr } = stubXr(true);
    xr.requestSession.mockRejectedValue(new Error('No headset'));
    const error = vi.spyOn(console, 'error').mockImplementation(() => {});
    const { now } = renderXr();
    await settle();
    await act(async () => { now()!.toggle(); });
    expect(error).toHaveBeenCalledWith('Could not start the VR session:', expect.any(Error));
    expect(now()).toMatchObject({ active: false });
    expect(renderer().xr.setSession).not.toHaveBeenCalled();
  });

  it('a support answer that lands after unmount is dropped', async () => {
    const { xr } = stubXr(true);
    let resolve!: (v: boolean) => void;
    xr.isSessionSupported.mockReturnValue(new Promise<boolean>(r => { resolve = r; }));
    const { unmount, now } = renderXr();
    unmount();
    await act(async () => { resolve(true); await Promise.resolve(); });
    expect(now()).toBeNull();
  });
});

describe('VRVideoPlayer - looking around by moving the device', () => {
  // The sensor is only used while the video plays
  const play = (video: HTMLVideoElement, on = true) => act(() => {
    Object.defineProperty(video, 'paused', { configurable: true, value: !on });
    video.dispatchEvent(new Event(on ? 'play' : 'pause'));
  });
  const phone = () => vi.spyOn(window, 'matchMedia').mockImplementation(q => ({ matches: q === '(pointer: coarse)' }) as MediaQueryList);
  const settle = () => act(async () => { await Promise.resolve(); });
  type Reading = [alpha: number | null, beta: number | null, gamma: number | null];
  const sensor = (over: object = {}) => {
    vi.stubGlobal('DeviceOrientationEvent', over);
    vi.stubGlobal('isSecureContext', true);
  };
  const move = (...[alpha, beta, gamma]: Reading) => act(() => {
    window.dispatchEvent(Object.assign(new Event('deviceorientation'), { alpha, beta, gamma }));
  });
  type Cam = Obj & { quaternion: { x: number; y: number; z: number; w: number } };
  // Where the camera looks, degrees: left is positive, up is positive
  const look = () => {
    act(() => { renderer().loop!(); });
    const { x, y, z, w } = (camera() as unknown as Cam).quaternion;
    const [fx, fy, fz] = rotate([x, y, z, w], [0, 0, -1]);
    return { yaw: Math.atan2(-fx, -fz) * 180 / Math.PI, pitch: Math.asin(fy) * 180 / Math.PI };
  };
  const latest = (fn: ReturnType<typeof vi.fn>) => fn.mock.lastCall![0] as GyroControl | null;
  const turnOn = async (fn: ReturnType<typeof vi.fn>) => { await act(async () => { latest(fn)!.toggle(); }); };
  beforeEach(() => localStorage.clear());
  afterEach(() => { vi.unstubAllGlobals(); });

  it('is offered once a real reading arrives, and never for a flat video', () => {
    sensor();
    const onGyro = vi.fn();
    const { rerender, props, video } = renderPlayer({ onGyro });
    play(video);
    move(null, null, null);
    expect(latest(onGyro)).toBeNull();
    move(10, 90, 0);
    expect(latest(onGyro)).toMatchObject({ active: false });
    rerender(<VRVideoPlayer {...props} projection="flat" />);
    expect(latest(onGyro)).toBeNull();
  });

  it('starts from the view there is, follows the phone, adds a drag, and hands back to the drag controls', async () => {
    sensor();
    const onGyro = vi.fn();
    const { video } = renderPlayer({ onGyro });
    play(video);
    move(200, 70, 0);
    await turnOn(onGyro);
    expect(latest(onGyro)!.active).toBe(true);
    expect(controls().enabled).toBe(true);     // until there is a reading
    move(200, 90, 0);
    expect(controls().enabled).toBe(false);
    expect(look().yaw).toBeCloseTo(0);
    expect(look().pitch).toBeCloseTo(0);
    move(230, 90, 0);
    expect(look().yaw).toBeCloseTo(30);
    move(200, 110, 0);
    expect(look().pitch).toBeCloseTo(20);
    move(200, 90, 0);

    const el = sizedPicture();
    fireEvent.pointerDown(el, { pointerId: 1, clientX: 100, clientY: 100 });
    fireEvent.pointerMove(el, { pointerId: 1, clientX: 150, clientY: 100 });
    fireEvent.pointerUp(el, { pointerId: 1, clientX: 150, clientY: 100 });
    expect(look().yaw).toBeCloseTo(27);        // 50 of 200 px x 0.3 x 360°

    await turnOn(onGyro);
    expect(latest(onGyro)!.active).toBe(false);
    expect(controls().enabled).toBe(true);
    // The camera stands opposite to where it looks, which is what OrbitControls reads
    const { x, z } = camera().position;
    expect(Math.atan2(x, z) * 180 / Math.PI).toBeCloseTo(27);
    expect(Math.hypot(x, z)).toBeCloseTo(0.1);
  });

  it('keeps the drag controls off across VR projections, and leaves a flat video alone', async () => {
    sensor();
    const onGyro = vi.fn();
    const { rerender, props, video } = renderPlayer({ onGyro });
    play(video);
    move(0, 90, 0);
    await turnOn(onGyro);
    move(0, 90, 0);
    rerender(<VRVideoPlayer {...props} projection="360-mono" />);
    expect(controls().enabled).toBe(false);
    rerender(<VRVideoPlayer {...props} projection="flat" />);
    expect(controls().enabled).toBe(false);
    const before = look();
    move(90, 90, 0);
    expect(look()).toEqual(before);
    // The straight-ahead reset came after the hand-back
    expect(controls().reset).toHaveBeenCalledTimes(1);
    rerender(<VRVideoPlayer {...props} projection="360-mono" />);
    move(0, 90, 0);
    expect(controls().enabled).toBe(false);
    expect(latest(onGyro)!.active).toBe(true);
  });

  it('on a phone it follows by itself, in mono too, unless it was switched off there', async () => {
    sensor();
    phone();
    const onGyro = vi.fn();
    const first = renderPlayer({ onGyro, projection: '180-mono' });
    play(first.video);
    move(0, 90, 0);
    await settle();
    expect(latest(onGyro)!.active).toBe(true);
    move(0, 90, 0);
    move(30, 90, 0);
    expect(look().yaw).toBeCloseTo(30);
    await turnOn(onGyro);                      // off
    first.unmount();

    play(renderPlayer({ onGyro }).video);
    move(0, 90, 0);
    await settle();
    expect(latest(onGyro)).toMatchObject({ active: false });
  });

  it('listens to the sensor only while a VR video plays', async () => {
    sensor();
    phone();
    const live = new Set<unknown>();
    const { addEventListener: add, removeEventListener: remove } = window;
    vi.spyOn(window, 'addEventListener').mockImplementation((type: string, fn: unknown, o?: unknown) => {
      if (type === 'deviceorientation') live.add(fn);
      add.call(window, type, fn as EventListener, o as boolean);
    });
    vi.spyOn(window, 'removeEventListener').mockImplementation((type: string, fn: unknown, o?: unknown) => {
      if (type === 'deviceorientation') live.delete(fn);
      remove.call(window, type, fn as EventListener, o as boolean);
    });
    const listening = () => live.size;
    const { rerender, props, video, unmount } = renderPlayer({ projection: 'flat' });
    play(video);
    expect(listening()).toBe(0);
    rerender(<VRVideoPlayer {...props} projection="360-mono" />);
    expect(listening()).toBe(1);
    move(0, 90, 0);
    await settle();
    expect(listening()).toBe(1);
    play(video, false);
    expect(listening()).toBe(0);
    play(video);
    expect(listening()).toBe(1);
    rerender(<VRVideoPlayer {...props} projection="flat" />);
    expect(listening()).toBe(0);
    rerender(<VRVideoPlayer {...props} projection="360-mono" />);
    expect(listening()).toBe(1);
    unmount();
    expect(listening()).toBe(0);
  });

  it('keeps the view over a pause, though the sensor starts from another direction', async () => {
    sensor();
    phone();
    const { video } = renderPlayer();
    play(video);
    move(0, 90, 0);
    await settle();
    move(0, 90, 0);
    move(30, 90, 0);
    play(video, false);
    expect(look().yaw).toBeCloseTo(30);
    play(video);
    move(200, 90, 0);
    expect(look().yaw).toBeCloseTo(30);
    move(210, 90, 0);
    expect(look().yaw).toBeCloseTo(40);
  });

  it('asks on iOS, and says so when refused', async () => {
    const requestPermission = vi.fn().mockResolvedValue('denied');
    sensor({ requestPermission });
    Object.defineProperty(navigator, 'maxTouchPoints', { configurable: true, value: 5 });
    const onGyro = vi.fn();
    play(renderPlayer({ onGyro }).video);
    await turnOn(onGyro);
    expect(notify).toHaveBeenCalledWith(expect.objectContaining({ type: 'error', title: 'No access to motion' }));
    expect(latest(onGyro)!.active).toBe(false);
    requestPermission.mockResolvedValue('granted');
    await turnOn(onGyro);
    expect(latest(onGyro)!.active).toBe(true);
    delete (navigator as { maxTouchPoints?: number }).maxTouchPoints;
  });
});
