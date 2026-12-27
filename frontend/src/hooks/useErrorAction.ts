import { useNavigate } from 'react-router-dom';
import { settingsTab } from '../routes';
import { notify } from '../lib/notify';
import { isSettingsTabVisible } from '../utils/settingsTabs';
import { useHiddenSettingsTabs, useUpgradeYtdlp } from './useSettings';
import type { ErrorInfo } from '../types';

/** What the place showing an error can do itself. */
export interface ErrorHandlers {
  onRetry?: () => void;
  retryLabel?: string;
  onQuality?: () => void;
  /** Runs before leaving for Settings - a dialog closes itself. */
  onLeave?: () => void;
}

export interface ErrorButton {
  label: string;
  run: () => void;
  pending: boolean;
}

/**
 * Turns an explained error's suggested action into a button, or null when it
 * would lead nowhere: this place can't retry, or the settings tab it belongs to
 * is hidden while the secured view is locked. A hidden tab isn't hinted at
 * either - and until the hidden list is in, every tab counts as hidden.
 */
export function useErrorAction(unlocked: boolean) {
  const navigate = useNavigate();
  const { data: hidden } = useHiddenSettingsTabs();
  const upgrade = useUpgradeYtdlp();

  const canOpen = (tab: string) => unlocked || (!!hidden && isSettingsTabVisible(tab, hidden, false));

  const runUpgrade = async () => {
    try {
      const res = await upgrade.mutateAsync();
      if (res.error) throw new Error(res.error);
      notify(res.upgraded
        ? { type: 'success', title: 'yt-dlp upgraded', message: `${res.old_version} → ${res.new_version}. Now retry the download.`, duration: 7000 }
        : { type: 'info', title: 'yt-dlp is already up to date', message: `Version ${res.new_version}`, duration: 7000 });
    } catch (e) {
      notify({ type: 'error', title: 'yt-dlp upgrade failed', message: (e as Error).message, duration: 7000 });
    }
  };

  return (info: ErrorInfo | null | undefined, on: ErrorHandlers = {}): ErrorButton | null => {
    const action = info?.action;
    if (!action) return null;
    const button = (run: (() => void) | undefined, label = action.label, pending = false) =>
      (run ? { label, run, pending } : null);
    switch (action.kind) {
      case 'settings': {
        const tab = action.tab;
        return tab && canOpen(tab) ? button(() => { on.onLeave?.(); navigate(settingsTab(tab)); }) : null;
      }
      // The upgrade button lives on the Jobs tab, so it is as hidden as that is
      case 'upgrade_ytdlp':
        return canOpen('jobs') ? button(runUpgrade, upgrade.isPending ? 'Upgrading…' : action.label, upgrade.isPending) : null;
      case 'retry': return button(on.onRetry, on.retryLabel);
      case 'quality': return button(on.onQuality);
      default: return null;
    }
  };
}
