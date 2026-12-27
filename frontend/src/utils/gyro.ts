// Looking around a VR video by moving the phone: the rotation maths, and what
// the browser says about its motion sensor. Kept free of three.js so it can be
// tested as it is.

/** x, y, z, w - three's order. */
export type Quat = [number, number, number, number];

export function multiply(a: Quat, b: Quat): Quat {
  const [ax, ay, az, aw] = a;
  const [bx, by, bz, bw] = b;
  return [
    aw * bx + ax * bw + ay * bz - az * by,
    aw * by - ax * bz + ay * bw + az * bx,
    aw * bz + ax * by - ay * bx + az * bw,
    aw * bw - ax * bx - ay * by - az * bz,
  ];
}

/** The opposite rotation (of a unit quaternion). */
export const inverse = ([x, y, z, w]: Quat): Quat => [-x, -y, -z, w];

export function rotation(axis: [number, number, number], angle: number): Quat {
  const s = Math.sin(angle / 2);
  return [axis[0] * s, axis[1] * s, axis[2] * s, Math.cos(angle / 2)];
}

/** Where `v` points after the rotation `q`. */
export function rotate(q: Quat, v: [number, number, number]): [number, number, number] {
  const [x, y, z] = multiply(multiply(q, [...v, 0]), inverse(q));
  return [x, y, z];
}

const RAD = Math.PI / 180;

/**
 * Which way the back of the device looks, as a camera rotation (looking down
 * -Z, +Y up), from a `deviceorientation` reading in degrees. `screenAngle` is
 * how far the page is turned on the device, so turning the phone on its side
 * turns the page and not the view.
 */
export function deviceRotation(alpha: number, beta: number, gamma: number, screenAngle: number): Quat {
  // The spec's Z-X'-Y'' angles, with its up (Z) as our Y
  const device = multiply(
    multiply(rotation([0, 1, 0], alpha * RAD), rotation([1, 0, 0], beta * RAD)),
    rotation([0, 0, 1], -gamma * RAD),
  );
  // The camera looks out of the back, not the top edge
  const outOfTheBack = multiply(device, rotation([1, 0, 0], -Math.PI / 2));
  return multiply(outOfTheBack, rotation([0, 0, 1], -screenAngle * RAD));
}

/** What to put in front of every reading so that the device's pose `device` shows `view`. */
export const anchor = (view: Quat, device: Quat): Quat => multiply(view, inverse(device));

/**
 * `base` for a sensor that was off for a while. Its compass direction starts
 * somewhere new each time, so the view keeps the direction it had; up, down and
 * the horizon come from gravity and stay true.
 */
export function resumeAnchor(base: Quat, before: Quat, now: Quat): Quat {
  // Looking (nearly) straight up or down has no direction: use the top edge's
  const steep = Math.abs(rotate(before, [0, 0, -1])[1]) > 0.9;
  const heading = (q: Quat) => {
    const [x, , z] = rotate(q, steep ? [0, 1, 0] : [0, 0, -1]);
    return Math.atan2(-x, -z);
  };
  return multiply(base, rotation([0, 1, 0], heading(before) - heading(now)));
}

/** A drag's share of a full turn per picture height, the same as the drag controls'. */
export const DRAG_SPEED = 0.3;

/**
 * `base` after dragging the picture by (dx, dy) pixels while the device is at
 * `device`: sideways turns about the video's vertical, up and down about the
 * view's own horizontal, wherever the phone has turned it.
 */
export function dragAnchor(base: Quat, device: Quat, dx: number, dy: number, height: number): Quat {
  const perPixel = (2 * Math.PI * DRAG_SPEED) / (height > 0 ? height : 1);
  const right = rotate(multiply(base, device), [1, 0, 0]);
  const turned = multiply(multiply(rotation([0, 1, 0], dx * perPixel), rotation(right, dy * perPixel)), base);
  const length = Math.hypot(...turned);
  return turned.map(n => n / length) as Quat;
}

// ---- The browser's side ----

type WithPermission = { requestPermission?: () => Promise<'granted' | 'denied'> };
const sensorEvent = () =>
  (window as { DeviceOrientationEvent?: WithPermission }).DeviceOrientationEvent;

export const screenAngle = () =>
  window.screen?.orientation?.angle ?? (window as { orientation?: number }).orientation ?? 0;

/** Real readings only: a computer without a sensor sends one event full of nulls. */
export function watchDevice(onRotation: (q: Quat) => void): () => void {
  const read = (e: DeviceOrientationEvent) => {
    if (e.alpha === null || e.beta === null || e.gamma === null) return;
    onRotation(deviceRotation(e.alpha, e.beta, e.gamma, screenAngle()));
  };
  window.addEventListener('deviceorientation', read);
  return () => window.removeEventListener('deviceorientation', read);
}

/**
 * Calls back once if there is a motion sensor to use. Browsers only give one to
 * a page on HTTPS (or localhost). iOS says nothing until asked, and asking
 * needs a tap, so there any touch device counts.
 */
export function detectGyro(onFound: () => void): () => void {
  const event = sensorEvent();
  if (!event || window.isSecureContext === false) return () => {};
  if (event.requestPermission) {
    if (navigator.maxTouchPoints > 0) onFound();
    return () => {};
  }
  const stop = watchDevice(() => { stop(); onFound(); });
  return stop;
}

// On by itself on a phone or tablet, unless it was switched off there.
const KEY = 'downlee:gyro';

export function wantsGyro(): boolean {
  if (!window.matchMedia('(pointer: coarse)').matches) return false;
  try { return localStorage.getItem(KEY) !== 'off'; } catch { return true; }
}

export function rememberGyro(on: boolean) {
  try { localStorage.setItem(KEY, on ? 'on' : 'off'); } catch { /* it is asked again next time */ }
}

/** Ask for the sensor where that is needed (iOS); it only asks from a tap, and is a no without one unless already allowed. */
export async function allowGyro(): Promise<boolean> {
  const event = sensorEvent();
  if (!event?.requestPermission) return true;
  try {
    return (await event.requestPermission()) === 'granted';
  } catch {
    return false;
  }
}
