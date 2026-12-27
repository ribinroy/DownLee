import { useEffect, useRef } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Loader2 } from 'lucide-react';
import type { JobSchedule as Schedule } from '../api';
import { qk } from '../api/queryKeys';
import { useUpgradeYtdlp, useYtdlpUpdate, useYtdlpVersion } from '../hooks/useSettings';
import { announceUpdate } from '../lib/announceUpdate';
import { useErrorToast } from '../lib/notify';
import { updateProgress } from '../utils/ytdlpUpdate';
import { JobSchedule } from './JobSchedule';

/**
 * Settings → Jobs: the installed yt-dlp, an update now, and its schedule.
 *
 * An update runs on the server and can wait hours for a download to end, so
 * the button only starts it. The outcome is a toast on whichever page saw it
 * running, whoever started it, and stays on the "Last run" line.
 */
export function YtdlpUpdateCard({ schedule, tz }: { schedule: Schedule | undefined; tz: string | null }) {
  const qc = useQueryClient();
  const version = useYtdlpVersion();
  const { data: update, error } = useYtdlpUpdate();
  const upgrade = useUpgradeYtdlp();
  useErrorToast(upgrade.error, "Couldn't start the update");
  useErrorToast(error, "Couldn't load the yt-dlp update");

  const running = !!update?.running;
  const wasRunning = useRef(false);
  useEffect(() => {
    if (wasRunning.current && !running) {
      qc.invalidateQueries({ queryKey: qk.ytdlpVersion() });
      qc.invalidateQueries({ queryKey: qk.jobSchedules() });
      if (update?.last) announceUpdate(update.last);
    }
    wasRunning.current = running;
  }, [running, update, qc]);

  const busy = running || upgrade.isPending;
  const installed = version.data?.version;
  const changed = update?.last_update;
  const skipped = update?.skipped;

  return (
    <div className="bg-slate-700/30 rounded-lg p-4 mb-4">
      <h3 className="text-white font-medium text-sm">yt-dlp</h3>
      <p className="text-xs text-slate-400 mt-0.5">
        {installed ? `Current version: ${installed}`
          : version.data || version.error ? "It doesn't start. Upgrading may repair it." : 'Checking version...'}
      </p>
      {changed && (
        <p className="text-[11px] text-slate-500 mt-0.5">
          Last updated {new Date(changed.at).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })}
          {changed.from && ` from ${changed.from}`}
        </p>
      )}

      {skipped && !busy && (
        <div className="mt-3 flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
          <AlertTriangle className="w-4 h-4 shrink-0 text-amber-400" />
          <div className="min-w-0 break-words">
            <p>{skipped.version} doesn't work here: {skipped.reason}. It is left out until a newer version is out.</p>
            <button
              onClick={() => upgrade.mutate(true)}
              className="mt-1 py-1 font-medium text-amber-300 underline underline-offset-2 hover:text-amber-100"
            >
              Try {skipped.version} again
            </button>
          </div>
        </div>
      )}

      <button
        onClick={() => upgrade.mutate(false)}
        disabled={busy}
        className="w-full bg-cyan-600 hover:bg-cyan-700 text-white font-medium py-2 rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2 mt-3"
      >
        {busy ? (<><Loader2 className="w-4 h-4 animate-spin" />Upgrading...</>) : 'Upgrade yt-dlp'}
      </button>
      <p className="text-[11px] text-slate-500 mt-2" role="status">
        {running && update
          ? updateProgress(update)
          : 'Waits for running downloads, tests the new version, and goes back to the old one if it doesn\'t work.'}
      </p>

      <JobSchedule jobId="ytdlp_upgrade" schedule={schedule} tz={tz} />
    </div>
  );
}
