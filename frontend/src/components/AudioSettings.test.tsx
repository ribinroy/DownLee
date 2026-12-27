import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import * as api from '../api/audio';
import { renderWithClient } from '../test/queryWrapper';
import { captureToasts } from '../test/toasts';
import { AudioSettings } from './AudioSettings';

vi.mock('../api/audio', () => ({ fetchAudioSettings: vi.fn(), saveAudioSettings: vi.fn() }));
vi.mock('./FolderBrowser', () => ({
  FolderBrowser: ({ onConfirm, onClose, initialPath }: { onConfirm: (p: string[]) => void; onClose: () => void; initialPath: string | null }) => (
    <div data-testid="browser">
      <span>at {String(initialPath)}</span>
      <button onClick={() => onConfirm(['/mnt/a/Songs'])}>pick</button>
      <button onClick={onClose}>cancel</button>
    </div>
  ),
}));

const state = (over: Partial<api.AudioSettings> = {}): api.AudioSettings => ({
  folder: '/dl/Music', is_default: true, default_folder: '/dl/Music', problem: null, format: 'mp3', quality: 'best', ...over,
});

let toasts: ReturnType<typeof captureToasts>;
beforeEach(() => { vi.resetAllMocks(); toasts = captureToasts(); });
afterEach(() => { toasts.stop(); });

const show = async (s = state()) => {
  vi.mocked(api.fetchAudioSettings).mockResolvedValue(s);
  vi.mocked(api.saveAudioSettings).mockImplementation(async changes => ({ ...s, ...changes, folder: changes.folder ?? s.folder }));
  renderWithClient(<AudioSettings />);
  await screen.findByText('Music folder');
};

describe('AudioSettings', () => {
  it('picks a folder, and goes back to the default one', async () => {
    await show(state({ folder: '/mnt/old', is_default: false }));
    fireEvent.click(screen.getByRole('button', { name: 'Choose folder' }));
    expect(screen.getByText('at /mnt/old')).toBeInTheDocument();
    fireEvent.click(screen.getByText('pick'));
    expect(screen.queryByTestId('browser')).toBeNull();
    expect(await screen.findByText('/mnt/a/Songs')).toBeInTheDocument();
    expect(api.saveAudioSettings).toHaveBeenLastCalledWith({ folder: '/mnt/a/Songs' }, expect.anything());
    fireEvent.click(screen.getByRole('button', { name: 'Use default' }));
    await waitFor(() => expect(api.saveAudioSettings).toHaveBeenLastCalledWith({ folder: null }, expect.anything()));
  });

  it('saves the format and quality as they change', async () => {
    await show();
    expect(screen.queryByRole('button', { name: 'Use default' })).toBeNull();
    expect(screen.getByRole('button', { name: 'mp3' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'm4a' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'm4a' })).toHaveAttribute('aria-pressed', 'true'));
    expect(screen.getByText(/already AAC/)).toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', { name: 'Audio quality' }), { target: { value: '192' } });
    await waitFor(() => expect(api.saveAudioSettings).toHaveBeenLastCalledWith({ quality: '192' }, expect.anything()));
  });

  it('says why nothing can be saved in the folder, and why a save was refused', async () => {
    await show(state({ problem: '/dl/Music is not writable' }));
    expect(screen.getByRole('alert')).toHaveTextContent('/dl/Music is not writable');
    vi.mocked(api.saveAudioSettings).mockRejectedValue(new Error('no'));
    fireEvent.click(screen.getByRole('button', { name: 'm4a' }));
    await waitFor(() => expect(toasts.toasts).toMatchObject([{ type: 'error', title: "Couldn't save", message: 'no' }]));
    expect(screen.getByRole('button', { name: 'mp3' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('a failed load says so', async () => {
    vi.mocked(api.fetchAudioSettings).mockRejectedValue(new Error('down'));
    renderWithClient(<AudioSettings />);
    expect(await screen.findByText("Couldn't load the audio settings.")).toBeInTheDocument();
    expect(toasts.titles()).toEqual(["Couldn't load the audio settings"]);
  });
});
