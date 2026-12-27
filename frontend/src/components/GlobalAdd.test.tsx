import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { GlobalAdd, OWN_DROP_ATTR } from './GlobalAdd';

vi.mock('./AddUrlModal', () => ({
  AddUrlModal: ({ isOpen, onClose, initialUrl, initialFiles, showSecured }: { isOpen: boolean; onClose: () => void; initialUrl?: string | null; initialFiles?: File[] | null; showSecured?: boolean }) => (
    <div data-testid="modal" data-open={String(isOpen)} data-url={initialUrl ?? ''} data-files={(initialFiles ?? []).map(f => f.name).join(',')} data-secured={String(showSecured)}>
      <button onClick={onClose}>close-modal</button>
    </div>
  ),
}));
vi.mock('./DownloadQueue', () => ({
  DownloadQueueButton: ({ className, showSecured }: { className?: string; showSecured: boolean }) =>
    <div data-testid="queue" data-class={className} data-secured={String(showSecured)} />,
}));

function LocationProbe() {
  return <output data-testid="location">{useLocation().pathname}</output>;
}

const renderIt = ({ url = '/settings', showSecured = false, vpsReady = false } = {}) =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <input aria-label="field" />
      <div {...{ [OWN_DROP_ATTR]: '' }} data-testid="zone"><span data-testid="zone-child" /></div>
      <GlobalAdd showSecured={showSecured} vpsReady={vpsReady} onStop={vi.fn(async () => {})} />
      <LocationProbe />
    </MemoryRouter>,
  );

const modal = () => screen.getByTestId('modal');

const paste = (target: EventTarget, text: string) => {
  const ev = new Event('paste', { bubbles: true, cancelable: true });
  Object.defineProperty(ev, 'clipboardData', { value: { getData: () => text } });
  act(() => { target.dispatchEvent(ev); });
  return ev;
};

/** jsdom has no DragEvent; a plain event with a dataTransfer bolted on is
 *  what the window listeners read. */
const dragEvent = (type: string, over: { types?: string[]; files?: File[] } = {}) => {
  const ev = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperty(ev, 'dataTransfer', {
    value: { types: over.types ?? ['Files'], files: over.files ?? [], dropEffect: 'none' },
  });
  return ev;
};
const fire = (target: EventTarget, ev: Event) => { act(() => { target.dispatchEvent(ev); }); return ev; };
const torrent = (name: string) => new File(['x'], name, { type: 'application/x-bittorrent' });

beforeEach(() => { vi.clearAllMocks(); });

describe('GlobalAdd - paste a link', () => {
  it('a paste outside an input opens the add dialog with the text, on any page', () => {
    renderIt({ url: '/files' });
    expect(modal()).toHaveAttribute('data-open', 'false');
    const ev = paste(document.body, '  https://youtu.be/x  ');
    expect(ev.defaultPrevented).toBe(true);
    expect(modal()).toHaveAttribute('data-open', 'true');
    expect(modal()).toHaveAttribute('data-url', 'https://youtu.be/x');
  });

  it('is left to an input, to an empty clipboard, and to a page that handled it', () => {
    renderIt();
    expect(paste(screen.getByLabelText('field'), 'https://other').defaultPrevented).toBe(false);
    screen.getByLabelText('field').focus();
    expect(paste(document.body, 'https://focused').defaultPrevented).toBe(false);
    screen.getByLabelText('field').blur();
    paste(document.body, '   ');
    const handled = new Event('paste', { bubbles: true, cancelable: true });
    Object.defineProperty(handled, 'clipboardData', { value: { getData: () => 'https://x' } });
    handled.preventDefault();
    act(() => { document.body.dispatchEvent(handled); });
    expect(modal()).toHaveAttribute('data-open', 'false');
  });

  it('ignores a paste while the dialog is already open; closing clears the link', () => {
    renderIt();
    paste(document.body, 'https://first');
    paste(document.body, 'https://second');
    expect(modal()).toHaveAttribute('data-url', 'https://first');
    fireEvent.click(screen.getByText('close-modal'));
    expect(modal()).toHaveAttribute('data-open', 'false');
    expect(modal()).toHaveAttribute('data-url', '');
  });
});

describe('GlobalAdd - dropping .torrent files', () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  it('shows the drop overlay while files are dragged over, driven by a depth counter', () => {
    renderIt();
    fire(window, dragEvent('dragenter'));
    expect(screen.getByText('Drop .torrent files')).toBeInTheDocument();
    fire(window, dragEvent('dragenter'));   // a child element
    fire(window, dragEvent('dragleave'));
    expect(screen.getByText('Drop .torrent files')).toBeInTheDocument();
    fire(window, dragEvent('dragleave'));
    expect(screen.queryByText('Drop .torrent files')).toBeNull();
    const over = fire(window, dragEvent('dragover'));
    expect(over.defaultPrevented).toBe(true);
    expect((over as unknown as { dataTransfer: { dropEffect: string } }).dataTransfer.dropEffect).toBe('copy');
  });

  it('dragging something that is not a file (text, a link) is ignored', () => {
    renderIt();
    const ev = fire(window, dragEvent('dragenter', { types: ['text/plain'] }));
    expect(ev.defaultPrevented).toBe(false);
    expect(screen.queryByText('Drop .torrent files')).toBeNull();
  });

  it('dropping .torrent files opens the add dialog preloaded with every one of them', () => {
    renderIt();
    fire(window, dragEvent('dragenter'));
    const drop = fire(window, dragEvent('drop', { files: [torrent('a.torrent'), new File(['x'], 'notes.txt', { type: 'text/plain' }), torrent('B.TORRENT')] }));
    expect(drop.defaultPrevented).toBe(true);
    expect(screen.queryByText('Drop .torrent files')).toBeNull();
    expect(modal()).toHaveAttribute('data-open', 'true');
    expect(modal()).toHaveAttribute('data-files', 'a.torrent,B.TORRENT');
    expect(modal()).toHaveAttribute('data-url', '');
    fireEvent.click(screen.getByText('close-modal'));
    expect(modal()).toHaveAttribute('data-files', '');
  });

  it('a drop with no .torrent in it flashes a rejection for 2.5s and opens nothing', () => {
    renderIt();
    fire(window, dragEvent('dragenter'));
    fire(window, dragEvent('drop', { files: [new File(['x'], 'photo.jpg', { type: 'image/jpeg' })] }));
    expect(screen.getByText('No .torrent files in that drop')).toBeInTheDocument();
    expect(modal()).toHaveAttribute('data-open', 'false');
    act(() => { vi.advanceTimersByTime(2499); });
    expect(screen.getByText('No .torrent files in that drop')).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(1); });
    expect(screen.queryByText('No .torrent files in that drop')).toBeNull();
  });

  it('a drop of non-files is left to the browser', () => {
    renderIt();
    const drop = fire(window, dragEvent('drop', { types: ['text/uri-list'] }));
    expect(drop.defaultPrevented).toBe(false);
    expect(modal()).toHaveAttribute('data-open', 'false');
  });

  it("an element's own drop zone (the explorer upload) keeps its drags and drops", () => {
    renderIt();
    fire(window, dragEvent('dragenter'));
    expect(screen.getByText('Drop .torrent files')).toBeInTheDocument();
    // Moving onto the zone: the overlay steps aside and nothing is claimed
    const over = fire(screen.getByTestId('zone-child'), dragEvent('dragover'));
    expect(over.defaultPrevented).toBe(false);
    expect(screen.queryByText('Drop .torrent files')).toBeNull();
    const drop = fire(screen.getByTestId('zone-child'), dragEvent('drop', { files: [torrent('a.torrent')] }));
    expect(drop.defaultPrevented).toBe(false);
    expect(modal()).toHaveAttribute('data-open', 'false');
    // Back out over the page: the overlay returns
    fire(document.body, dragEvent('dragover'));
    expect(screen.getByText('Drop .torrent files')).toBeInTheDocument();
  });
});

describe('GlobalAdd - floating buttons', () => {
  it('the + button opens the add dialog, which gets the secured flag', () => {
    renderIt({ showSecured: true });
    fireEvent.click(screen.getByLabelText('Add URL download'));
    expect(modal()).toHaveAttribute('data-open', 'true');
    expect(modal()).toHaveAttribute('data-secured', 'true');
    expect(screen.getByTestId('queue')).toHaveAttribute('data-secured', 'true');
  });

  it('the VPS button shows only when the VPS is ready and lifts the queue button above it', () => {
    renderIt();
    expect(screen.queryByLabelText('VPS files')).toBeNull();
    expect(screen.getByTestId('queue')).toHaveAttribute('data-class', 'bottom-20 sm:bottom-24');
  });

  it('with the VPS ready it goes to the VPS page, where it is no longer shown', () => {
    renderIt({ vpsReady: true });
    expect(screen.getByTestId('queue')).toHaveAttribute('data-class', 'bottom-36 sm:bottom-[10.5rem]');
    fireEvent.click(screen.getByLabelText('VPS files'));
    expect(screen.getByTestId('location')).toHaveTextContent('/vps');
    expect(screen.queryByLabelText('VPS files')).toBeNull();
    expect(screen.getByTestId('queue')).toHaveAttribute('data-class', 'bottom-20 sm:bottom-24');
  });
});
