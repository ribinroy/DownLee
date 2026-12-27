import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { SeekBar } from './SeekBar';

// jsdom lays nothing out: the bar is 1000 px wide from x = 100, so a 1000 s
// video is one second a pixel.
function renderBar(over: Partial<Omit<Parameters<typeof SeekBar>[0], 'onSeek' | 'onScrub'>> = {}) {
  const props = {
    time: 250, duration: 1000, buffered: 400, frames: [], interval: 100, stereo: 'mono' as const,
    onSeek: vi.fn<(t: number) => void>(), onScrub: vi.fn<(t: number | null) => void>(), ...over,
  };
  const view = render(<SeekBar {...props} />);
  const bar = screen.getByRole('slider', { name: 'Seek' });
  vi.spyOn(bar, 'getBoundingClientRect').mockReturnValue({
    left: 100, right: 1100, width: 1000, top: 0, bottom: 44, height: 44, x: 100, y: 0, toJSON: () => ({}),
  });
  return { ...view, bar, props };
}
const at = (x: number, pointerType = 'touch') => ({ pointerId: 1, clientX: 100 + x, pointerType, button: 0 });
const bubble = () => screen.queryByTestId('seek-preview');
const frames = [{ at: 50, url: '/0.jpg' }, { at: 150, url: '/1.jpg' }];

describe('SeekBar', () => {
  it('is a slider that says where it is, with the buffered stretch behind it', () => {
    const { bar } = renderBar();
    expect(bar).toHaveAttribute('aria-valuenow', '250');
    expect(bar).toHaveAttribute('aria-valuemax', '1000');
    expect(bar).toHaveAttribute('aria-valuetext', '4:10 of 16:40');
    expect(screen.getByTestId('seek-buffered')).toHaveStyle({ width: '40%' });
    // Tall enough for a finger, and a drag on it never scrolls the page
    expect(bar).toHaveClass('h-11', 'touch-none');
  });

  it('a drag previews all the way and seeks once, on release', () => {
    const { bar, props } = renderBar({ frames });
    fireEvent.pointerDown(bar, at(100));
    fireEvent.pointerMove(bar, at(160));
    expect(props.onSeek).not.toHaveBeenCalled();
    expect(props.onScrub).toHaveBeenLastCalledWith(160);
    expect(bar).toHaveAttribute('aria-valuenow', '160');
    expect(bubble()).toHaveTextContent('2:40');
    expect(bubble()!.querySelector('img')).toHaveAttribute('src', '/1.jpg');
    fireEvent.pointerMove(bar, at(5000));         // past the end
    fireEvent.pointerUp(bar, at(5000));
    expect(props.onSeek).toHaveBeenCalledTimes(1);
    expect(props.onSeek).toHaveBeenCalledWith(1000);
    expect(props.onScrub).toHaveBeenLastCalledWith(null);
    expect(bubble()).toBeNull();
  });

  it('a cancelled drag seeks nowhere', () => {
    const { bar, props } = renderBar();
    fireEvent.pointerDown(bar, at(100));
    fireEvent.pointerCancel(bar, at(100));
    fireEvent.pointerUp(bar, at(100));
    expect(props.onSeek).not.toHaveBeenCalled();
    expect(props.onScrub).toHaveBeenLastCalledWith(null);
  });

  it('a hovering mouse previews without dragging; a passing finger does not', () => {
    const { bar, props } = renderBar({ frames });
    fireEvent.pointerMove(bar, at(60));
    expect(bubble()).toBeNull();
    fireEvent.pointerMove(bar, at(60, 'mouse'));
    expect(bubble()).toHaveTextContent('1:00');
    expect(props.onScrub).not.toHaveBeenCalled();
    fireEvent.pointerLeave(bar, at(60, 'mouse'));
    expect(bubble()).toBeNull();
  });

  it('shows just the time when no picture is ready, or the right one isn’t', () => {
    const { bar, rerender, props } = renderBar();
    fireEvent.pointerMove(bar, at(500, 'mouse'));
    expect(bubble()).toHaveTextContent('8:20');
    expect(bubble()!.querySelector('img')).toBeNull();
    rerender(<SeekBar {...props} frames={frames} />);
    expect(bubble()!.querySelector('img')).toBeNull();
  });

  it('keeps the bubble inside the bar at both ends', () => {
    const { bar } = renderBar({ frames: [...frames, { at: 990, url: '/9.jpg' }] });
    fireEvent.pointerMove(bar, at(0, 'mouse'));
    expect(bubble()).toHaveStyle({ left: '96px', width: '192px' });
    fireEvent.pointerMove(bar, at(1000, 'mouse'));
    expect(bubble()).toHaveStyle({ left: '904px' });
    fireEvent.pointerMove(bar, at(120, 'mouse'));
    expect(bubble()).toHaveStyle({ left: '120px' });
  });

  it.each([
    ['sbs', 2, { width: '128px', height: '128px' }, { width: '200%', height: '100%' }],
    ['tb', 1, { width: '192px', height: '96px' }, { width: '100%', height: '200%' }],
    ['mono', 16 / 9, { width: '192px', height: '108px' }, { width: '100%', height: '100%' }],
  ] as const)('a %s file shows one eye', (stereo, aspect, box, img) => {
    const { bar } = renderBar({ frames, stereo, aspect });
    fireEvent.pointerMove(bar, at(50, 'mouse'));
    const picture = bubble()!.querySelector('img')!;
    expect(picture).toHaveStyle(img);
    expect(picture.parentElement).toHaveStyle(box);
    expect(picture.parentElement).toHaveClass('overflow-hidden');
  });

  it('takes the slider keys, and leaves left/right to the player', () => {
    const { bar, props } = renderBar();
    for (const [key, to] of [['Home', 0], ['End', 1000], ['PageUp', 280], ['PageDown', 220], ['ArrowUp', 255], ['ArrowDown', 245]] as const) {
      fireEvent.keyDown(bar, { key });
      expect(props.onSeek).toHaveBeenLastCalledWith(to);
    }
    props.onSeek.mockClear();
    fireEvent.keyDown(bar, { key: 'ArrowLeft' });
    expect(props.onSeek).not.toHaveBeenCalled();
  });

  it('does nothing before the length is known', () => {
    const { bar, props } = renderBar({ duration: 0, time: 0, buffered: 0 });
    fireEvent.pointerDown(bar, at(10));
    fireEvent.pointerMove(bar, at(10, 'mouse'));
    fireEvent.pointerUp(bar, at(10));
    expect(props.onSeek).not.toHaveBeenCalled();
    expect(bubble()).toBeNull();
  });
});
