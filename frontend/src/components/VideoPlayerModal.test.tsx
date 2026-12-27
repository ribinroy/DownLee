import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { VideoPlayerModal } from './VideoPlayerModal';

// The player itself has its own tests; here it only has to show up with the
// right inputs.
vi.mock('./VideoPlayer', () => ({
  VideoPlayer: ({ src, name, title, subtitles, onClose }: { src: string; name: string; title?: string; subtitles?: unknown; onClose?: () => void }) => (
    <div data-testid="player" data-src={src} data-name={name} data-subs={JSON.stringify(subtitles ?? null)}>
      <h3>{title}</h3>
      <button onClick={onClose}>Close</button>
      <button>Last</button>
    </div>
  ),
}));

afterEach(() => { delete (document as { fullscreenElement?: Element | null }).fullscreenElement; });

describe('VideoPlayerModal', () => {
  it('renders nothing while closed and leaves the page scrollable', () => {
    render(<VideoPlayerModal isOpen={false} onClose={() => {}} videoUrl="/v" title="Clip" />);
    expect(screen.queryByText('Clip')).toBeNull();
    expect(document.body.style.overflow).toBe('');
  });

  it('shows the title, mounts the player with its inputs and locks page scroll until closed', () => {
    const { unmount } = render(<VideoPlayerModal isOpen onClose={() => {}} videoUrl="/v.mp4" title="Clip.mkv" subtitles={{ downloadId: 3 }} />);
    expect(screen.getByRole('heading', { name: 'Clip.mkv' })).toBeInTheDocument();
    const player = screen.getByTestId('player');
    expect(player).toHaveAttribute('data-src', '/v.mp4');
    expect(player).toHaveAttribute('data-name', 'Clip.mkv');
    expect(player).toHaveAttribute('data-subs', '{"downloadId":3}');
    expect(document.body.style.overflow).toBe('hidden');
    unmount();
    expect(document.body.style.overflow).toBe('');
  });

  it('fills the page edge to edge as a named dialog', () => {
    render(<VideoPlayerModal isOpen onClose={() => {}} videoUrl="/v" title="Clip" />);
    const dialog = screen.getByRole('dialog', { name: 'Clip' });
    expect(dialog).toHaveClass('fixed', 'inset-x-0', 'top-0', 'h-[100dvh]', 'bg-black');
    expect(dialog.className).not.toMatch(/max-w|rounded|\bp[xy]?-/);
    expect(dialog).toContainElement(screen.getByTestId('player'));
    expect(dialog.children).toHaveLength(1);
  });

  it('takes the focus, keeps Tab inside, and gives the focus back', () => {
    const { rerender } = render(<><button>opener</button><VideoPlayerModal isOpen={false} onClose={() => {}} videoUrl="/v" title="Clip" /></>);
    screen.getByText('opener').focus();
    rerender(<><button>opener</button><VideoPlayerModal isOpen onClose={() => {}} videoUrl="/v" title="Clip" /></>);
    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveFocus();
    fireEvent.keyDown(dialog, { key: 'Tab', shiftKey: true });
    expect(screen.getByText('Last')).toHaveFocus();
    fireEvent.keyDown(screen.getByText('Last'), { key: 'Tab' });
    expect(screen.getByText('Close')).toHaveFocus();
    // Focus dropped on the page (a closed menu): Tab comes back in
    screen.getByText('Close').blur();
    fireEvent.keyDown(document.body, { key: 'Tab' });
    expect(screen.getByText('Close')).toHaveFocus();
    rerender(<><button>opener</button><VideoPlayerModal isOpen={false} onClose={() => {}} videoUrl="/v" title="Clip" /></>);
    expect(screen.getByText('opener')).toHaveFocus();
  });

  it('closes on the X button and Escape', () => {
    const onClose = vi.fn();
    render(<VideoPlayerModal isOpen onClose={onClose} videoUrl="/v" title="Clip" />);
    fireEvent.click(screen.getByText('Close'));
    expect(onClose).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(2);
    fireEvent.keyDown(document, { key: 'Enter' });
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it('lets Escape leave fullscreen first; only the next one closes', () => {
    const onClose = vi.fn();
    render(<VideoPlayerModal isOpen onClose={onClose} videoUrl="/v" title="Clip" />);
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, value: document.body });
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, value: null });
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
