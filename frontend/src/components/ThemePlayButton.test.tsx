import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import * as api from '../api';
import { ThemePlayButton, stopThemePlayback } from './ThemePlayButton';

vi.mock('../api', async (orig) => ({ ...(await orig<typeof api>()), ensureMediaToken: vi.fn() }));

// jsdom has no media playback: a stand-in Audio that keeps paused/src
class FakeAudio extends EventTarget {
  static last: FakeAudio;
  src = '';
  paused = true;
  readyState = 4;
  constructor() { super(); FakeAudio.last = this; }
  play() { this.paused = false; this.dispatchEvent(new Event('play')); return Promise.resolve(); }
  pause() { this.paused = true; this.dispatchEvent(new Event('pause')); }
}

beforeEach(() => {
  vi.stubGlobal('Audio', FakeAudio);
  vi.mocked(api.ensureMediaToken).mockResolvedValue('tok');
});
afterEach(() => { act(() => stopThemePlayback()); vi.unstubAllGlobals(); });

describe('ThemePlayButton', () => {
  it('plays the folder theme.mp3 through the stream route, pauses, and one plays at a time', async () => {
    render(<>
      <ThemePlayButton movieDir="/m/Dune" version={3} title="Dune" />
      <ThemePlayButton movieDir="/m/Heat" version={4} title="Heat" />
    </>);
    fireEvent.click(screen.getByRole('button', { name: 'Play the theme of Dune' }));
    const pause = await screen.findByRole('button', { name: 'Pause the theme of Dune' });
    expect(api.ensureMediaToken).toHaveBeenCalled();
    expect(FakeAudio.last.src).toContain('/api/files/stream?path=%2Fm%2FDune%2Ftheme.mp3');
    expect(FakeAudio.last.src).toMatch(/&v=3$/);
    expect(pause).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(screen.getByRole('button', { name: 'Play the theme of Heat' }));
    await screen.findByRole('button', { name: 'Pause the theme of Heat' });
    expect(screen.getByRole('button', { name: 'Play the theme of Dune' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Pause the theme of Heat' }));
    expect(await screen.findByRole('button', { name: 'Play the theme of Heat' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Play the theme of Heat' }));     // resume, same file
    await screen.findByRole('button', { name: 'Pause the theme of Heat' });
  });

  it('a file that cannot play says so', async () => {
    const { captureToasts } = await import('../test/toasts');
    const toasts = captureToasts();
    render(<ThemePlayButton movieDir="/m/Gone" version={1} title="Gone" />);
    fireEvent.click(screen.getByRole('button', { name: 'Play the theme of Gone' }));
    await screen.findByRole('button', { name: 'Pause the theme of Gone' });
    act(() => { FakeAudio.last.paused = true; FakeAudio.last.dispatchEvent(new Event('error')); });
    await waitFor(() => expect(toasts.titles()).toContain("Couldn't play the theme"));
    expect(screen.getByRole('button', { name: 'Play the theme of Gone' })).toBeInTheDocument();
    toasts.stop();
  });

  it('unmounting the one playing stops it', async () => {
    const { unmount } = render(<ThemePlayButton movieDir="/m/A" version={1} title="A" />);
    fireEvent.click(screen.getByRole('button', { name: 'Play the theme of A' }));
    await screen.findByRole('button', { name: 'Pause the theme of A' });
    unmount();
    expect(FakeAudio.last.paused).toBe(true);
  });
});
