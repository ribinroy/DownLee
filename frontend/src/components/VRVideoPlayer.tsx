import { useRef, useEffect, useState, useCallback } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { splitProjection, wrapSubtitle, fitFlatPlane, fisheyeUv, FISHEYE_FOV, type Projection, type Stereo } from '../utils/vr';
import {
  SEEK_STEP, DOUBLE_TAP_MS, TapDetector, tapZone, inVolumeZone, swipeDirection, swipeVolume, wheelFov, pinchFov, zoomFactor,
} from '../utils/playerGestures';
import { seekTo, setVolume, togglePlay } from '../utils/player';
import { allowGyro, anchor, detectGyro, dragAnchor, multiply, rememberGyro, resumeAnchor, rotate, wantsGyro, watchDevice, DRAG_SPEED, type Quat } from '../utils/gyro';
import { notify } from '../lib/notify';
import type { GyroControl, XrControl } from './player/PlayerControls';

interface VRVideoPlayerProps {
  /** The player's own <video>, kept playing across projection switches. */
  video: HTMLVideoElement;
  /** A sphere for 180°/360°, a fitted plane for a flat video. */
  projection: Projection;
  /** Lens field of view in degrees, for a fisheye projection (`fisheyeFov(name)`). */
  fisheyeFov?: number;
  /** Current subtitle cue, drawn on a plane in front of the viewer. */
  subtitle: string;
  /** Lift the subtitle clear of the controls, where they cover its usual place. */
  raiseSubtitle?: boolean;
  /** A single tap by touch or pen: the player shows or hides its controls. */
  onTap?: () => void;
  /** Told when the browser offers a headset, and when a session starts or ends. */
  onXr?: (xr: XrControl | null) => void;
  /** Told when the view can follow the device's motion sensor (VR only), and when it does. */
  onGyro?: (gyro: GyroControl | null) => void;
}

/**
 * The picture, and only that: draws the shared <video> on a plane or sphere,
 * with the gestures made on it and the headset session. The controls are
 * `player/PlayerControls`, drawn over it.
 */

// Layers: three's WebXR camera enables layer 1 on the left eye and 2 on the
// right, so a stereo file is two hemispheres, one per layer, each mapped to
// its half of the frame. Mono content sits on layer 0, which every camera
// sees. The desktop camera also takes layer 1, so it shows the left eye.
/**
 * Swipe up/down on the right third to set the volume. Switched off for now:
 * a vertical drag there turned the sphere-look into a volume change too
 * easily. Flip back to true to bring it back - the gesture code is intact.
 */
export const VOLUME_SWIPE = false;

const LEFT = 1;
const RIGHT = 2;
const RADIUS = 500;
const FOV = 75;
// A flat video is a plane this far in front of a fixed camera, sized to fit
// the view (`fitFlatPlane`) - the renderer's `object-fit: contain`. Nearer
// than the sphere, further than the subtitle plane (20, parented to the
// camera, drawn on top regardless).
const FLAT_DISTANCE = 30;

/** Squeeze full-frame UVs onto one eye's half of a stereo frame. */
function halveUv(uv: THREE.BufferAttribute, stereo: Stereo, eye: 'left' | 'right') {
  if (stereo === 'mono') return;
  for (let i = 0; i < uv.count; i++) {
    if (stereo === 'sbs') {
      // Left eye is the left half of the frame.
      uv.setX(i, uv.getX(i) * 0.5 + (eye === 'right' ? 0.5 : 0));
    } else {
      // Top/bottom: left eye on top. uv.y runs 0 at the bottom, 1 at the top.
      uv.setY(i, uv.getY(i) * 0.5 + (eye === 'left' ? 0.5 : 0));
    }
  }
  uv.needsUpdate = true;
}

/**
 * A fisheye eye: a spherical cap of the lens's field of view around -Z
 * (straight ahead, like the 180° sphere), its UVs computed per vertex from
 * the vertex's direction with the equidistant mapping (`fisheyeUv`). The
 * UVs follow the positions, so the cap's azimuth seam carries no seam in
 * the picture. A 200°/220° lens is a cap past the hemisphere - the extra
 * reaches behind your shoulders, as the camera saw it.
 */
function fisheyeGeometry(fovDeg: number, stereo: Stereo, eye: 'left' | 'right') {
  const fov = Math.min(Math.max(fovDeg, 60), 360);
  // SphereGeometry's theta runs from +Y; rotating -90° about X turns +Y into -Z.
  const geometry = new THREE.SphereGeometry(RADIUS, 64, 48, 0, Math.PI * 2, 0, (fov * Math.PI) / 360);
  geometry.rotateX(-Math.PI / 2);
  // Inverted, as the equirect sphere is, so the faces point inward. The UVs
  // below are read from the final positions, so the mirror can't flip them.
  geometry.scale(-1, 1, 1);
  const pos = geometry.attributes.position as THREE.BufferAttribute;
  const uv = geometry.attributes.uv as THREE.BufferAttribute;
  for (let i = 0; i < pos.count; i++) {
    const [u, v] = fisheyeUv(pos.getX(i), pos.getY(i), pos.getZ(i), fov);
    uv.setXY(i, u, v);
  }
  uv.needsUpdate = true;
  halveUv(uv, stereo, eye);
  return geometry;
}

function eyeGeometry(layout: '180' | '360', stereo: Stereo, eye: 'left' | 'right') {
  const phiLength = layout === '180' ? Math.PI : Math.PI * 2;
  // The sphere is inverted (scale -1 on x) so the texture faces inward;
  // this start angle puts the middle of the frame straight ahead (-Z),
  // which is where a headset looks when the session starts.
  const phiStart = Math.PI * 1.5 - phiLength / 2;
  const geometry = new THREE.SphereGeometry(RADIUS, 64, 32, phiStart, phiLength);
  geometry.scale(-1, 1, 1);
  halveUv(geometry.attributes.uv as THREE.BufferAttribute, stereo, eye);
  return geometry;
}

// The subtitle is text on a canvas, mapped onto a plane parented to the
// camera, so it stays in front of you however you turn - in the headset too.
const SUB_W = 1024;
const SUB_H = 320;
const SUB_DISTANCE = 20;
const SUB_PLANE_W = 18.6;
const SUB_Y = -6.5;
// Where the controls' two rows end up in a view this short (a phone on its
// side) the subtitle would sit behind them; this is
// the gap between the big play button and the seek bar.
const SHORT_VIEW = 500;
const SUB_Y_RAISED = -5.3;

function drawSubtitle(canvas: HTMLCanvasElement, text: string) {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.clearRect(0, 0, SUB_W, SUB_H);
  const lines = wrapSubtitle(text);
  if (!lines.length) return;
  const font = (px: number) => `600 ${px}px system-ui, -apple-system, "Segoe UI", sans-serif`;
  let size = lines.length > 3 ? 40 : 52;
  ctx.font = font(size);
  // A full line in a wide font is broader than the canvas: shrink, don't cut
  const widest = Math.max(...lines.map(line => ctx.measureText(line).width));
  if (widest > SUB_W - 40) {
    size = Math.floor((size * (SUB_W - 40)) / widest);
    ctx.font = font(size);
  }
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.lineJoin = 'round';
  ctx.lineWidth = size / 6;
  ctx.strokeStyle = 'rgba(0,0,0,0.9)';
  ctx.fillStyle = '#fff';
  const lineH = size * 1.25;
  const top = SUB_H / 2 - ((lines.length - 1) * lineH) / 2;
  lines.forEach((line, i) => {
    ctx.strokeText(line, SUB_W / 2, top + i * lineH);
    ctx.fillText(line, SUB_W / 2, top + i * lineH);
  });
}

export function VRVideoPlayer({ video, projection, fisheyeFov = FISHEYE_FOV, subtitle, raiseSubtitle = false, onTap, onXr, onGyro }: VRVideoPlayerProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const sceneRef = useRef<{
    renderer: THREE.WebGLRenderer;
    scene: THREE.Scene;
    camera: THREE.PerspectiveCamera;
    controls: OrbitControls;
    texture: THREE.VideoTexture;
    subPlane: THREE.Mesh;
    subCanvas: HTMLCanvasElement;
    subTexture: THREE.CanvasTexture;
    /** Resize the flat plane (if any) to the current view and video shape. */
    fitFlat: () => void;
    /** Shrink the subtitle to a narrow view, and lift it off the controls. */
    fitSubtitle: () => void;
    /**
     * Set while the device's motion turns the view, instead of the drag
     * controls: the view is `base` x `device`. `base` is null until the first
     * reading, which is taken to be the view there already is.
     */
    gyro: { base: Quat | null; device: Quat; drag: (dx: number, dy: number, height: number) => void } | null;
  } | null>(null);
  const meshesRef = useRef<THREE.Mesh[]>([]);
  const flatRef = useRef<THREE.Mesh | null>(null);
  const raiseRef = useRef(raiseSubtitle);
  const flat = projection === 'flat';

  const [xrSupported, setXrSupported] = useState(false);
  const [inXr, setInXr] = useState(false);
  const [gyroFound, setGyroFound] = useState(false);
  const [gyroOn, setGyroOn] = useState(false);

  // Scene, renderer, controls - built once per video element.
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(FOV, container.clientWidth / container.clientHeight, 0.1, 1000);
    camera.position.set(0, 0, 0.1);
    camera.layers.enable(LEFT);
    scene.add(camera);

    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setSize(container.clientWidth, container.clientHeight);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.xr.enabled = true;
    container.appendChild(renderer.domElement);

    const texture = new THREE.VideoTexture(video);
    texture.minFilter = THREE.LinearFilter;
    texture.magFilter = THREE.LinearFilter;
    texture.colorSpace = THREE.SRGBColorSpace;

    const subCanvas = document.createElement('canvas');
    subCanvas.width = SUB_W;
    subCanvas.height = SUB_H;
    const subTexture = new THREE.CanvasTexture(subCanvas);
    subTexture.colorSpace = THREE.SRGBColorSpace;
    const subMat = new THREE.MeshBasicMaterial({ map: subTexture, transparent: true, depthTest: false });
    // 20 units out, ~50° wide, a little below eye level: readable without
    // covering the action.
    const subPlane = new THREE.Mesh(new THREE.PlaneGeometry(SUB_PLANE_W, SUB_PLANE_W * (SUB_H / SUB_W)), subMat);
    subPlane.position.set(0, SUB_Y, -SUB_DISTANCE);
    subPlane.renderOrder = 10;
    subPlane.visible = false;
    camera.add(subPlane);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableZoom = false;
    controls.enablePan = false;
    controls.rotateSpeed = -DRAG_SPEED;
    controls.target.set(0, 0, 0);
    // The straight-ahead pose, restored when a flat plane replaces the sphere.
    controls.saveState();

    // setAnimationLoop (not rAF) is what lets WebXR drive the frame rate.
    renderer.setAnimationLoop(() => {
      const gyro = sceneRef.current?.gyro;
      if (!renderer.xr.isPresenting) {
        if (gyro?.base) camera.quaternion.set(...multiply(gyro.base, gyro.device));
        else if (controls.enabled) controls.update();
      }
      renderer.render(scene, camera);
    });

    const fitFlat = () => {
      const plane = flatRef.current;
      if (!plane) return;
      const videoAspect = video.videoWidth && video.videoHeight ? video.videoWidth / video.videoHeight : 16 / 9;
      const { width, height } = fitFlatPlane(FOV, FLAT_DISTANCE, camera.aspect, videoAspect);
      plane.scale.set(width, height, 1);
    };

    const fitSubtitle = () => {
      const h = container.clientHeight;
      if (!h) return;
      // A portrait phone sees less across than the plane is wide
      const { width } = fitFlatPlane(FOV, SUB_DISTANCE, camera.aspect, 1000);
      const scale = Math.min(1, (width * 0.96) / SUB_PLANE_W);
      subPlane.scale.set(scale, scale, 1);
      subPlane.position.set(0, raiseRef.current && h < SHORT_VIEW ? SUB_Y_RAISED : SUB_Y, -SUB_DISTANCE);
    };

    const resize = () => {
      const w = container.clientWidth;
      const h = container.clientHeight;
      if (!w || !h) return;
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
      fitFlat();
      fitSubtitle();
    };
    fitSubtitle();
    const ro = new ResizeObserver(resize);
    ro.observe(container);
    // The plane's shape is the video's, known once the metadata is in.
    video.addEventListener('loadedmetadata', fitFlat);

    sceneRef.current = { renderer, scene, camera, controls, texture, subPlane, subCanvas, subTexture, fitFlat, fitSubtitle, gyro: null };

    let cancelled = false;
    if (navigator.xr?.isSessionSupported) {
      navigator.xr.isSessionSupported('immersive-vr')
        .then(ok => { if (!cancelled) setXrSupported(ok); })
        .catch(() => {});
    }

    return () => {
      cancelled = true;
      ro.disconnect();
      video.removeEventListener('loadedmetadata', fitFlat);
      renderer.setAnimationLoop(null);
      const session = renderer.xr.getSession();
      if (session) session.end().catch(() => {});
      controls.dispose();
      for (const m of meshesRef.current) {
        m.geometry.dispose();
        (m.material as THREE.Material).dispose();
      }
      meshesRef.current = [];
      flatRef.current = null;
      subPlane.geometry.dispose();
      subMat.dispose();
      subTexture.dispose();
      texture.dispose();
      renderer.dispose();
      if (container.contains(renderer.domElement)) container.removeChild(renderer.domElement);
      sceneRef.current = null;
    };
  }, [video]);

  // The sphere(s) - or the flat plane - follow the projection; everything else stays.
  useEffect(() => {
    const s = sceneRef.current;
    if (!s) return;
    for (const m of meshesRef.current) {
      s.scene.remove(m);
      m.geometry.dispose();
      (m.material as THREE.Material).dispose();
    }
    flatRef.current = null;
    const { layout, stereo } = splitProjection(projection);
    const meshes: THREE.Mesh[] = [];
    if (layout === 'flat') {
      // A unit plane straight ahead, scaled to fit by fitFlat. Dragging
      // a flat picture around makes no sense, so the camera is pinned
      // back to its straight-ahead pose - a sphere may have left it turned.
      const plane = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial({ map: s.texture }));
      plane.position.set(0, 0, -FLAT_DISTANCE);
      meshes.push(plane);
      flatRef.current = plane;
      s.controls.reset();
      s.controls.enabled = false;
      // A zoom left on the sphere must not crop the plane.
      s.camera.fov = FOV;
      s.camera.updateProjectionMatrix();
      s.fitFlat();
    } else {
      s.controls.enabled = !s.gyro?.base;
      const geometry = (eye: 'left' | 'right') => layout === 'fisheye'
        ? fisheyeGeometry(fisheyeFov, stereo, eye)
        : eyeGeometry(layout, stereo, eye);
      if (stereo === 'mono') {
        const mesh = new THREE.Mesh(geometry('left'), new THREE.MeshBasicMaterial({ map: s.texture }));
        meshes.push(mesh);
      } else {
        const left = new THREE.Mesh(geometry('left'), new THREE.MeshBasicMaterial({ map: s.texture }));
        left.layers.set(LEFT);
        const right = new THREE.Mesh(geometry('right'), new THREE.MeshBasicMaterial({ map: s.texture }));
        right.layers.set(RIGHT);
        meshes.push(left, right);
      }
    }
    meshes.forEach(m => s.scene.add(m));
    meshesRef.current = meshes;
    // `video` too: a new element rebuilds the scene above (declared first, so
    // it runs first), and the meshes have to be built into that scene again.
  }, [projection, fisheyeFov, video]);

  // Subtitle cue -> canvas texture; redrawn only when the text changes.
  useEffect(() => {
    const s = sceneRef.current;
    if (!s) return;
    const text = subtitle.trim();
    s.subPlane.visible = !!text;
    if (text) {
      drawSubtitle(s.subCanvas, text);
      s.subTexture.needsUpdate = true;
    }
  }, [subtitle]);

  useEffect(() => {
    raiseRef.current = raiseSubtitle;
    sceneRef.current?.fitSubtitle();
  }, [raiseSubtitle]);

  const enterXr = useCallback(async () => {
    const s = sceneRef.current;
    if (!s || !navigator.xr) return;
    try {
      const session = await navigator.xr.requestSession('immersive-vr', {
        optionalFeatures: ['local-floor', 'bounded-floor'],
      });
      session.addEventListener('end', () => setInXr(false));
      await s.renderer.xr.setSession(session);
      setInXr(true);
      // A headset session is user activation enough for autoplay.
      void video.play().catch(() => {});
    } catch (err) {
      console.error('Could not start the VR session:', err);
    }
  }, [video]);

  const exitXr = useCallback(() => {
    sceneRef.current?.renderer.xr.getSession()?.end().catch(() => {});
  }, []);

  useEffect(() => {
    onXr?.(xrSupported ? { active: inXr, toggle: () => { if (inXr) exitXr(); else void enterXr(); } } : null);
  }, [onXr, xrSupported, inXr, enterXr, exitXr]);

  // ---- Looking around by moving the device (see utils/gyro.ts) ----
  // The sensor costs battery, so it only runs while a VR video plays here:
  // never for a flat one, on pause, or in a headset session (which has its own).
  const [playing, setPlaying] = useState(!video.paused);
  useEffect(() => {
    const read = () => setPlaying(!video.paused);
    read();
    const events = ['play', 'pause', 'ended'];
    events.forEach(e => video.addEventListener(e, read));
    return () => events.forEach(e => video.removeEventListener(e, read));
  }, [video]);
  const sensorWanted = !flat && playing && !inXr;

  useEffect(() => {
    if (!sensorWanted || gyroFound) return;
    return detectGyro(() => {
      setGyroFound(true);
      if (wantsGyro()) void allowGyro().then(ok => { if (ok) setGyroOn(true); });
    });
  }, [sensorWanted, gyroFound]);

  // Who turns the view. Declared after the projection's effect, whose reset for
  // a flat video has to come after this one's cleanup. On pause the view stays
  // where it is, and drags still move it.
  useEffect(() => {
    const s = sceneRef.current;
    if (!s || !gyroOn || flat) return;
    const gyro: NonNullable<typeof s.gyro> = {
      base: null,
      device: [0, 0, 0, 1],
      drag(dx, dy, height) { if (this.base) this.base = dragAnchor(this.base, this.device, dx, dy, height); },
    };
    s.gyro = gyro;
    return () => {
      s.gyro = null;
      // The drag controls go on from here. They read the view from where the
      // camera stands around the centre, and level the horizon.
      if (gyro.base) {
        const [x, y, z] = rotate(multiply(gyro.base, gyro.device), [0, 0, 0.1]);
        s.camera.position.set(x, y, z);
      }
      s.controls.enabled = true;
    };
  }, [gyroOn, flat, video]);

  // The sensor itself, feeding the above.
  useEffect(() => {
    const s = sceneRef.current;
    const gyro = s?.gyro;
    if (!s || !gyro || !gyroOn || !sensorWanted) return;
    let first = true;
    return watchDevice(device => {
      if (!gyro.base) {
        const { x, y, z, w } = s.camera.quaternion;
        gyro.base = anchor([x, y, z, w], device);
        s.controls.enabled = false;
      } else if (first) {
        gyro.base = resumeAnchor(gyro.base, gyro.device, device);
      }
      first = false;
      gyro.device = device;
    });
  }, [gyroOn, sensorWanted, video]);

  const toggleGyro = useCallback(async () => {
    if (gyroOn) { setGyroOn(false); rememberGyro(false); return; }
    if (await allowGyro()) { setGyroOn(true); rememberGyro(true); }
    else notify({ type: 'error', title: 'No access to motion', message: 'Allow motion and orientation access for this site, then reload the page.' });
  }, [gyroOn]);

  useEffect(() => {
    onGyro?.(gyroFound && !flat ? { active: gyroOn, toggle: () => void toggleGyro() } : null);
  }, [onGyro, gyroFound, flat, gyroOn, toggleGyro]);

  // ---- Gestures on the picture (see utils/playerGestures.ts) ----
  // A transient label where the gesture happened: "+5 s" on the right,
  // "Volume 60%" while swiping, "Zoom 1.5×" in the middle.
  const [hud, setHud] = useState<{ text: string; zone: 'left' | 'center' | 'right'; n: number } | null>(null);
  const hudTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const hudCount = useRef(0);
  const flash = useCallback((text: string, zone: 'left' | 'center' | 'right', hold = 700) => {
    hudCount.current += 1;
    setHud({ text, zone, n: hudCount.current });
    if (hudTimer.current) clearTimeout(hudTimer.current);
    hudTimer.current = setTimeout(() => setHud(null), hold);
  }, []);
  useEffect(() => () => { if (hudTimer.current) clearTimeout(hudTimer.current); }, []);

  // A lone tap is only known to be one once no second follows
  const loneTap = useRef<ReturnType<typeof setTimeout> | null>(null);
  const onTapRef = useRef(onTap);
  useEffect(() => { onTapRef.current = onTap; });
  useEffect(() => () => { if (loneTap.current) clearTimeout(loneTap.current); }, []);

  const taps = useRef(new TapDetector({ maxDelay: DOUBLE_TAP_MS }));
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const swipe = useRef<{ id: number; x: number; y: number; volume: number; mode: 'pending' | 'volume' | 'other'; inZone: boolean } | null>(null);
  const pinch = useRef<{ dist: number; fov: number } | null>(null);

  const local = (e: React.PointerEvent) => {
    const r = e.currentTarget.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top, w: r.width, h: r.height };
  };
  const fingerDistance = () => {
    const [a, b] = Array.from(pointers.current.values());
    return a && b ? Math.hypot(a.x - b.x, a.y - b.y) : 0;
  };
  const setFov = useCallback((fov: number) => {
    const s = sceneRef.current;
    if (!s || s.camera.fov === fov) return;
    s.camera.fov = fov;
    s.camera.updateProjectionMatrix();
    flash(`Zoom ${zoomFactor(fov, FOV).toFixed(1)}×`, 'center');
  }, [flash]);

  const onPointerDown = (e: React.PointerEvent) => {
    const { x, y, w } = local(e);
    pointers.current.set(e.pointerId, { x, y });
    taps.current.start(e.pointerId, x, y, e.timeStamp);
    if (pointers.current.size === 2) {
      // Two fingers: a pinch (VR only - the plane has nothing to zoom into),
      // and whatever the first finger was doing is over.
      if (swipe.current?.mode === 'volume' && !flat) { const s = sceneRef.current; if (s) s.controls.enabled = !s.gyro?.base; }
      swipe.current = null;
      pinch.current = !flat && sceneRef.current ? { dist: fingerDistance(), fov: sceneRef.current.camera.fov } : null;
      return;
    }
    if (pointers.current.size > 2) return;
    swipe.current = { id: e.pointerId, x, y, volume: video.volume, mode: 'pending', inZone: VOLUME_SWIPE && inVolumeZone(x, w) };
  };

  const onPointerMove = (e: React.PointerEvent) => {
    if (!pointers.current.has(e.pointerId)) return;
    const { x, y, h } = local(e);
    const from = pointers.current.get(e.pointerId)!;
    pointers.current.set(e.pointerId, { x, y });
    taps.current.move(e.pointerId, x, y);
    const p = pinch.current;
    if (p && pointers.current.size === 2) {
      setFov(pinchFov(p.fov, p.dist, fingerDistance()));
      return;
    }
    const sw = swipe.current;
    if (!sw || sw.id !== e.pointerId) return;
    if (sw.mode === 'pending') {
      const dir = swipeDirection(x - sw.x, y - sw.y);
      if (!dir) return;
      if (dir === 'vertical' && sw.inZone) {
        sw.mode = 'volume';
        // Taken from the drag controls for the rest of this touch; OrbitControls
        // stops rotating at once but still cleans up on the pointer's up.
        const s = sceneRef.current;
        if (s) s.controls.enabled = false;
      } else {
        sw.mode = 'other';
      }
    }
    // The drag controls are off while the device turns the view
    if (sw.mode === 'other') sceneRef.current?.gyro?.drag(x - from.x, y - from.y, h);
    if (sw.mode === 'volume') {
      const v = swipeVolume(sw.volume, y - sw.y, h / 2);
      setVolume(video, v);
      flash(`Volume ${Math.round(v * 100)}%`, 'right');
    }
  };

  const onPointerEnd = (e: React.PointerEvent) => {
    if (!pointers.current.has(e.pointerId)) return;
    const { x, y, w } = local(e);
    pointers.current.delete(e.pointerId);
    if (pointers.current.size < 2) pinch.current = null;
    const sw = swipe.current;
    if (sw && sw.id === e.pointerId) {
      if (sw.mode === 'volume' && !flat) { const s = sceneRef.current; if (s) s.controls.enabled = !s.gyro?.base; }
      swipe.current = null;
    }
    const tap = e.type === 'pointerup' ? taps.current.end(e.pointerId, x, y, e.timeStamp) : (taps.current.cancel(), null);
    if (loneTap.current && tap) clearTimeout(loneTap.current);
    if (tap === 'tap' && e.pointerType !== 'mouse') {
      loneTap.current = setTimeout(() => onTapRef.current?.(), DOUBLE_TAP_MS);
    }
    if (tap !== 'double') return;
    const zone = tapZone(x, w);
    if (zone === 'back') {
      seekTo(video, video.currentTime - SEEK_STEP);
      flash(`−${SEEK_STEP} s`, 'left');
    } else if (zone === 'forward') {
      seekTo(video, video.currentTime + SEEK_STEP);
      flash(`+${SEEK_STEP} s`, 'right');
    } else {
      togglePlay(video);
    }
  };

  // The wheel zooms a VR video. React's wheel listener is passive, so this is
  // a native one that can keep the page from scrolling under the player.
  useEffect(() => {
    const el = containerRef.current;
    if (!el || flat) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const s = sceneRef.current;
      if (s) setFov(wheelFov(s.camera.fov, e.deltaY));
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [flat, setFov]);

  return (
    <div className="relative w-full h-full bg-black overflow-hidden">
      <div
        ref={containerRef}
        className={`w-full h-full touch-none select-none ${flat ? '' : 'cursor-grab active:cursor-grabbing'}`}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerEnd}
        onPointerCancel={onPointerEnd}
        data-testid="picture"
      />

      {hud && (
        <div
          key={hud.n}
          role="status"
          className={`absolute inset-y-0 w-1/3 flex items-center justify-center pointer-events-none ${
            hud.zone === 'left' ? 'left-0' : hud.zone === 'right' ? 'right-0' : 'left-1/3'
          }`}
        >
          <span className="px-3 py-1.5 rounded-full bg-black/60 text-white text-sm font-medium tabular-nums animate-[hud-fade_0.7s_ease-in_forwards]">
            {hud.text}
          </span>
        </div>
      )}
    </div>
  );
}
