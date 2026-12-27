import { describe, it, expect, vi, afterEach } from 'vitest';
import { allowGyro, anchor, detectGyro, deviceRotation, dragAnchor, inverse, multiply, resumeAnchor, rotate, rotation, type Quat } from './gyro';

const close = (a: number[], b: number[]) => a.forEach((n, i) => expect(n).toBeCloseTo(b[i], 5));
const forward = (q: Quat) => rotate(q, [0, 0, -1]);
const up = (q: Quat) => rotate(q, [0, 1, 0]);
// q and -q are the same rotation, so compare where they look
const sameView = (a: Quat, b: Quat) => { close(forward(a), forward(b)); close(up(a), up(b)); };

afterEach(() => { vi.unstubAllGlobals(); });

describe('deviceRotation', () => {
  it('upright looks ahead, flat on its back looks down', () => {
    close(forward(deviceRotation(0, 90, 0, 0)), [0, 0, -1]);
    close(up(deviceRotation(0, 90, 0, 0)), [0, 1, 0]);
    close(forward(deviceRotation(0, 0, 0, 0)), [0, -1, 0]);
  });

  it('turning left looks left, tilting back looks up', () => {
    close(forward(deviceRotation(90, 90, 0, 0)), [-1, 0, 0]);
    expect(forward(deviceRotation(0, 120, 0, 0))[1]).toBeCloseTo(0.5);
  });

  it('a phone on its side with the page turned along is upright too', () => {
    // Turned left (landscape, angle 90): the top edge points left
    const q = deviceRotation(90, 0, -90, 90);
    close(forward(q), [0, 0, -1]);
    close(up(q), [0, 1, 0]);
  });
});

describe('anchoring', () => {
  it('shows the given view at the reading it was made for, however the phone is held', () => {
    const view = rotation([0, 1, 0], 0.7);
    for (const reading of [[10, 40, 5], [300, 170, -20], [0, 90, 0]]) {
      const device = deviceRotation(reading[0], reading[1], reading[2], 0);
      close(multiply(anchor(view, device), device), view);
    }
  });

  it('a sensor that starts again elsewhere keeps the direction, and real tilts', () => {
    const base = anchor([0, 0, 0, 1], deviceRotation(20, 90, 0, 0));
    const before = deviceRotation(50, 90, 0, 0);
    const same = deviceRotation(300, 90, 0, 0);
    sameView(multiply(resumeAnchor(base, before, same), same), multiply(base, before));
    const tilted = deviceRotation(300, 120, 0, 0);
    expect(forward(multiply(resumeAnchor(base, before, tilted), tilted))[1]).toBeCloseTo(0.5);
    // Held over your head
    const [over, again] = [deviceRotation(50, 175, 0, 0), deviceRotation(300, 175, 0, 0)];
    sameView(multiply(resumeAnchor(base, over, again), again), multiply(base, over));
  });

  it('a drag right looks left, a drag down looks up, also with the phone turned away', () => {
    const device = deviceRotation(90, 90, 0, 0);          // looking at -X
    const base: Quat = [0, 0, 0, 1];
    const sideways = forward(multiply(dragAnchor(base, device, 50, 0, 200), device));
    expect(sideways[1]).toBeCloseTo(0);
    expect(sideways[2]).toBeGreaterThan(0.4);              // left of -X is +Z
    const q = multiply(dragAnchor(base, device, 0, 50, 200), device);
    expect(forward(q)[1]).toBeCloseTo(Math.sin(0.3 * Math.PI / 2));
    expect(rotate(q, [1, 0, 0])[1]).toBeCloseTo(0);        // the horizon stays level
    close(multiply(q, inverse(q)), [0, 0, 0, 1]);
  });
});

describe('the sensor', () => {
  it('is not looked for without one, or on a page without HTTPS', () => {
    const add = vi.spyOn(window, 'addEventListener');
    vi.stubGlobal('DeviceOrientationEvent', undefined);
    detectGyro(vi.fn());
    vi.stubGlobal('DeviceOrientationEvent', {});
    vi.stubGlobal('isSecureContext', false);
    detectGyro(vi.fn());
    expect(add).not.toHaveBeenCalled();
  });

  it('permission: only iOS has to be asked, and an error is a no', async () => {
    vi.stubGlobal('DeviceOrientationEvent', {});
    expect(await allowGyro()).toBe(true);
    vi.stubGlobal('DeviceOrientationEvent', { requestPermission: () => Promise.reject(new Error('no tap')) });
    expect(await allowGyro()).toBe(false);
  });
});
