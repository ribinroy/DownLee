import type { Download } from '../types';
import type { RowAction } from './listKeys';

/** What a download's row offers right now. Its buttons and the keyboard
 *  shortcuts both read this, so a key can't do what no button does. */
export interface OfferedActions {
  /** Play it, or show it in Files. Its folder can be opened too. */
  view: boolean;
  rename: boolean;
  /** `retry` starts a failed/stopped one again, `resume` carries on a paused one. */
  restart: 'retry' | 'resume' | null;
  /** `leave` the queue; `pause` at once; `confirm` = stop, after asking. */
  stop: 'leave' | 'pause' | 'confirm' | null;
}

export function offeredActions({ status, downloaded_from }: Pick<Download, 'status' | 'downloaded_from'>): OfferedActions {
  const telegram = downloaded_from === 'telegram';
  const pausable = telegram || downloaded_from === 'vps';
  const done = status === 'done';
  return {
    view: done,
    rename: done,
    restart: status === 'failed' || (status === 'stopped' && !telegram) ? 'retry'
      : status === 'paused' && pausable ? 'resume' : null,
    stop: status === 'waiting' ? 'leave'
      : status === 'downloading' ? (telegram ? 'confirm' : 'pause')
        : status === 'paused' && pausable ? 'confirm' : null,
  };
}

const NOW: Record<Download['status'], string> = {
  downloading: "It's still downloading",
  waiting: "It's waiting in the queue",
  done: "It's finished",
  failed: "It isn't running",
  stopped: "It isn't running",
  paused: "It's paused",
};

/** Why a key does nothing on this row, or null when its button is there. */
export function whyNot(download: Pick<Download, 'status' | 'downloaded_from'>, action: RowAction): { title: string; message: string } | null {
  const offered = offeredActions(download);
  const now = NOW[download.status];
  switch (action) {
    case 'play': return offered.view ? null : { title: 'Nothing to open yet', message: now };
    case 'folder': return offered.view ? null : { title: 'No file to show yet', message: now };
    case 'rename': return offered.rename ? null : { title: 'Only a finished download can be renamed', message: now };
    case 'retry': return offered.restart ? null : {
      title: 'Nothing to retry',
      message: download.status === 'stopped' ? 'A stopped Telegram download comes back with Resume all in the queue' : now,
    };
    case 'stop': return offered.stop ? null : { title: 'Nothing to stop', message: now };
    case 'delete': return null;
  }
}
