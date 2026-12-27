import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { settingsTab } from '../routes';
import { notify } from '../lib/notify';
import { isSettingsTabVisible } from '../utils/settingsTabs';
import { useHiddenSettingsTabs, useUpgradeYtdlp, useYtdlpUpdate } from './useSettings';
import { announceUpdate } from '../lib/announceUpdate';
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

  // An update can wait for running downloads, so it is followed from here on
  const [following, setFollowing] = useState(false);
  const { data: update } = useYtdlpUpdate(following);
  if (following && update && !update.running && !upgrade.isPending) setFollowing(false);
  const wasFollowing = useRef(false);
  useEffect(() => {
    if (wasFollowing.current && !following && update?.last) announceUpdate(update.last);
    wasFollowing.current = following;
  }, [following, update]);

  const runUpgrade = async () => {
    try {
      const state = await upgrade.mutateAsync(false);
      setFollowing(true);
      if (state.running) {
        notify({
          type: 'info', title: 'Updating yt-dlp', duration: 7000,
          message: 'It waits for running downloads first. You can retry this one when it is done.',
        });
      }
    } catch (e) {
      notify({ type: 'error', title: "Couldn't start the yt-dlp update", message: (e as Error).message, duration: 7000 });
    }
  };
  const upgrading = upgrade.isPending || following;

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
        return canOpen('jobs') ? button(runUpgrade, upgrading ? 'Upgrading…' : action.label, upgrading) : null;
      case 'retry': return button(on.onRetry, on.retryLabel);
      case 'quality': return button(on.onQuality);
      default: return null;
    }
  };
}
