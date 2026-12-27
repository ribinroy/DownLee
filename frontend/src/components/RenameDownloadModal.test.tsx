import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import * as api from '../api';
import { notify } from '../lib/notify';
import { qk } from '../api/queryKeys';
import { renderWithClient } from '../test/queryWrapper';
import { makeDownload, makeDownloadPages } from '../test/fixtures';
import { RenameDownloadModal } from './RenameDownloadModal';

vi.mock('../api', () => ({ fetchRenameInfo: vi.fn(), renameDownload: vi.fn() }));
vi.mock('../lib/notify', async importOriginal => ({ ...await importOriginal<typeof import('../lib/notify')>(), notify: vi.fn() }));

const d = makeDownload({ id: 7, file: 'ABC.mp4', status: 'done', subfolder: 'ABC' });
const info: api.RenameInfo = { name: 'ABC', ext: '.mp4', is_dir: false, path: '/m/ABC/ABC.mp4', folder: 'ABC', sidecars: ['ABC.srt', 'ABC.nfo'] };
const result: api.RenameResult = {
  renamed: true, download: { ...d, file: 'New.mp4', subfolder: 'New' }, path: '/m/New/New.mp4', folder: 'New', sidecars: 2, note: null,
};

const open = async () => {
  const onClose = vi.fn();
  const utils = renderWithClient(<RenameDownloadModal download={d} onClose={onClose} />);
  utils.client.setQueryData(qk.downloads({}), makeDownloadPages([d]));
  const input = await screen.findByLabelText<HTMLInputElement>('New name');
  return { ...utils, onClose, input };
};
const submit = () => fireEvent.submit(screen.getByRole('dialog'));

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.fetchRenameInfo).mockResolvedValue(info);
  vi.mocked(api.renameDownload).mockResolvedValue(result);
});

describe('RenameDownloadModal', () => {
  it('edits the stem, shows the extension as fixed and says what goes along', async () => {
    const { input } = await open();
    expect(input.value).toBe('ABC');
    expect(input.selectionEnd).toBe(3);            // selected, ready to type over
    expect(screen.getByText('.mp4')).toBeInTheDocument();
    expect(screen.getByText('Also renames its folder and 2 files named after it.')).toBeInTheDocument();
  });

  it('Enter saves: the row is patched at once, a toast says the new name, the dialog closes', async () => {
    const { input, onClose, client } = await open();
    fireEvent.change(input, { target: { value: ' New ' } });
    submit();
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(api.renameDownload).toHaveBeenCalledWith(7, 'New');
    expect(notify).toHaveBeenCalledWith({ type: 'success', title: 'Renamed', message: 'New.mp4' });
    const rows = client.getQueryData<ReturnType<typeof makeDownloadPages>>(qk.downloads({}))!.pages[0].downloads;
    expect(rows[0]).toMatchObject({ file: 'New.mp4', subfolder: 'New' });
  });

  it('a note is part of the toast; nothing to rename is said as such', async () => {
    vi.mocked(api.renameDownload).mockResolvedValueOnce({ ...result, note: 'No lens' })
      .mockResolvedValueOnce({ ...result, renamed: false, download: d });
    const { input } = await open();
    fireEvent.change(input, { target: { value: 'New' } });
    submit();
    await waitFor(() => expect(notify).toHaveBeenCalledWith(expect.objectContaining({ message: 'New.mp4 - No lens' })));
    submit();
    await waitFor(() => expect(notify).toHaveBeenCalledWith(expect.objectContaining({ title: 'Name unchanged' })));
  });

  it('an empty or unchanged name cannot be saved', async () => {
    const { input } = await open();
    const button = screen.getByRole('button', { name: 'Rename' });
    expect(button).toBeDisabled();
    fireEvent.change(input, { target: { value: '  ' } });
    expect(button).toBeDisabled();
    submit();
    expect(api.renameDownload).not.toHaveBeenCalled();
  });

  it('Escape and Cancel close without renaming', async () => {
    const { onClose } = await open();
    fireEvent.keyDown(window, { key: 'Escape' });
    fireEvent.click(screen.getByText('Cancel'));
    expect(onClose).toHaveBeenCalledTimes(2);
    expect(api.renameDownload).not.toHaveBeenCalled();
  });

  it('a refused rename keeps the dialog and what was typed', async () => {
    vi.mocked(api.renameDownload).mockRejectedValue(new Error('"New.mp4" already exists here'));
    const { input, onClose, client } = await open();
    fireEvent.change(input, { target: { value: 'New' } });
    submit();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Rename' })).toBeEnabled());
    expect(onClose).not.toHaveBeenCalled();
    expect(input.value).toBe('New');
    expect(client.getQueryData<ReturnType<typeof makeDownloadPages>>(qk.downloads({}))!.pages[0].downloads[0].file).toBe('ABC.mp4');
  });

  it('says why a download cannot be renamed instead of offering it', async () => {
    vi.mocked(api.fetchRenameInfo).mockRejectedValue(new Error('Its file is no longer on disk'));
    renderWithClient(<RenameDownloadModal download={d} onClose={() => {}} />);
    expect(await screen.findByText('Its file is no longer on disk')).toBeInTheDocument();
    expect(screen.queryByLabelText('New name')).toBeNull();
    expect(screen.getByText('Close')).toBeInTheDocument();
  });
});
