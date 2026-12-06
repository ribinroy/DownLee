import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import { Key, Server } from 'lucide-react';
import * as api from '../api';
import { renderWithClient } from '../test/queryWrapper';
import { captureToasts } from '../test/toasts';
import { SettingsVisibility } from './SettingsVisibility';

vi.mock('../api', async (orig) => ({
  ...(await orig<typeof api>()),
  fetchHiddenSettingsTabs: vi.fn(), saveHiddenSettingsTabs: vi.fn(),
}));

const tabs = [
  { id: 'password', label: 'Password', description: 'Change it', icon: Key },
  { id: 'vps', label: 'VPS Connection', description: 'SSH', icon: Server },
];
const sw = (label: string) => screen.getByRole('switch', { name: `Hide ${label} unless unlocked` });

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.fetchHiddenSettingsTabs).mockResolvedValue(['vps']);
});

describe('SettingsVisibility', () => {
  it('shows each tab with its switch reflecting the saved list', async () => {
    renderWithClient(<SettingsVisibility tabs={tabs} />);
    expect(await screen.findByText('VPS Connection')).toBeInTheDocument();
    expect(sw('VPS Connection')).toHaveAttribute('aria-checked', 'true');
    expect(sw('Password')).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByText(/1 of 2 shown normally/)).toBeInTheDocument();
  });

  it('hiding a tab saves the whole list and flips the switch at once', async () => {
    vi.mocked(api.saveHiddenSettingsTabs).mockImplementation(async h => h);
    renderWithClient(<SettingsVisibility tabs={tabs} />);
    await screen.findByText('Password');
    fireEvent.click(sw('Password'));
    await waitFor(() => expect(api.saveHiddenSettingsTabs).toHaveBeenCalledWith(['vps', 'password']));
    await waitFor(() => expect(sw('Password')).toHaveAttribute('aria-checked', 'true'));
  });

  it('a refused save rolls the switch back and toasts the reason', async () => {
    const cap = captureToasts();
    vi.mocked(api.saveHiddenSettingsTabs).mockRejectedValue(new Error('nope'));
    renderWithClient(<SettingsVisibility tabs={tabs} />);
    await screen.findByText('Password');
    fireEvent.click(sw('VPS Connection'));
    await waitFor(() => expect(cap.toasts).toContainEqual(expect.objectContaining({ type: 'error', message: 'nope' })));
    expect(sw('VPS Connection')).toHaveAttribute('aria-checked', 'true');
    cap.stop();
  });

  it('says so when the list cannot be loaded', async () => {
    vi.mocked(api.fetchHiddenSettingsTabs).mockRejectedValue(new Error('down'));
    renderWithClient(<SettingsVisibility tabs={tabs} />);
    expect(await screen.findByText("Couldn't load the visibility settings.", {}, { timeout: 4000 })).toBeInTheDocument();
  });
});
