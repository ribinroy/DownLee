import { AlertTriangle, ArrowRight, CheckCircle, CircleDashed, HelpCircle, Loader2, PowerOff, RefreshCw } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { StatusItem, StatusState } from '../api/status';
import { useCheckStatus, useStatus } from '../hooks/useStatus';
import { useErrorToast } from '../lib/notify';
import { settingsTab } from '../routes';
import { STATE_LABEL, statusHeadline, statusSections, timeAgo } from '../utils/status';
import { useLayoutContext } from './Layout';

const LOOK: Record<StatusState, { icon: typeof CheckCircle; color: string }> = {
  ok: { icon: CheckCircle, color: 'text-emerald-400' },
  problem: { icon: AlertTriangle, color: 'text-red-400' },
  not_set_up: { icon: CircleDashed, color: 'text-slate-500' },
  off: { icon: PowerOff, color: 'text-slate-500' },
  unknown: { icon: HelpCircle, color: 'text-amber-400' },
};

type Tab = { id: string; label: string };

/** Settings → Status. `tabs` are the settings tabs shown right now: a fix in a
 *  tab that is hidden isn't linked, which would lead nowhere and give it away. */
export function StatusSettings({ tabs }: { tabs: Tab[] }) {
  const { showSecured } = useLayoutContext();
  const { data, error, isLoading } = useStatus(showSecured);
  const check = useCheckStatus(showSecured);
  useErrorToast(data && error, "Couldn't refresh the status");

  const busy = check.isPending || !!data?.items.some(i => i.checking);
  const headline = data && statusHeadline(data.items);

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3 mb-6">
        <p role="status" className="flex items-center gap-2 min-w-0 text-base font-medium text-white">
          {headline ? (
            <>
              <StateIcon state={headline.tone} className="w-5 h-5" />
              {headline.title}
            </>
          ) : isLoading ? (
            <><Loader2 className="w-5 h-5 shrink-0 animate-spin text-slate-400" /> Checking…</>
          ) : "Couldn't load the status"}
        </p>
        <button
          type="button"
          onClick={() => check.mutate()}
          disabled={busy || isLoading}
          className="flex items-center gap-2 px-3 py-2 rounded-lg text-sm text-white bg-slate-700 hover:bg-slate-600 transition-colors disabled:opacity-50"
        >
          <RefreshCw className={`w-4 h-4 ${busy ? 'animate-spin' : ''}`} /> Check again
        </button>
      </div>

      {!data && error && <p className="text-sm text-slate-400">{error.message}</p>}

      <div className="space-y-6">
        {data && statusSections(data.items).map(section => (
          <section key={section.id} aria-label={section.label}>
            <h3 className={`text-sm font-medium mb-2 ${section.id === 'problems' ? 'text-red-400' : 'text-slate-400'}`}>
              {section.label}
            </h3>
            <ul className="rounded-lg bg-slate-700/30 divide-y divide-slate-700/60">
              {section.items.map(item => (
                <Row key={item.id} item={item} now={data.now} tab={tabs.find(t => t.id === item.tab)} />
              ))}
            </ul>
          </section>
        ))}
      </div>
    </>
  );
}

function StateIcon({ state, className }: { state: StatusState; className: string }) {
  const { icon: Icon, color } = LOOK[state];
  return <Icon className={`shrink-0 ${color} ${className}`} aria-hidden />;
}

function Row({ item, now, tab }: { item: StatusItem; now: number; tab?: Tab }) {
  const idle = item.state === 'not_set_up' || item.state === 'off';
  // Repeating the message as "last error" would say nothing new
  const error = item.last_error && item.last_error.message !== item.message ? item.last_error : null;
  const linked = tab && (item.state === 'problem' || item.state === 'not_set_up');
  const when = item.checked_at
    ? `${item.group === 'workers' ? 'Last ran' : 'Checked'} ${timeAgo(item.checked_at, now)}` : null;

  return (
    <li aria-label={item.label} className="flex items-start gap-3 px-3 sm:px-4 py-3">
      <StateIcon state={item.state} className="w-4 h-4 mt-0.5" />
      <div className="flex-1 min-w-0">
        <div className="flex items-baseline justify-between gap-3">
          <span className={`text-sm font-medium ${idle ? 'text-slate-400' : 'text-white'}`}>{item.label}</span>
          <span className={`flex items-center gap-1.5 text-xs shrink-0 ${LOOK[item.state].color}`}>
            {item.checking && <Loader2 className="w-3 h-3 animate-spin" aria-label="Checking" />}
            {STATE_LABEL[item.state]}
          </span>
        </div>
        <p className={`text-sm break-words ${item.state === 'problem' ? 'text-slate-200' : 'text-slate-400'}`}>
          {item.message}{item.detail && ` ${item.detail}`}
        </p>
        {error && (
          <p className="text-xs text-slate-400 break-words mt-1">
            Last error, {timeAgo(error.at, now)}: {error.message}
          </p>
        )}
        {(when || linked) && (
          <div className="flex flex-wrap items-center gap-x-4 mt-1">
            {when && <span className="text-xs text-slate-500">{when}</span>}
            {linked && (
              <Link to={settingsTab(tab.id)} className="inline-flex items-center gap-1 py-1 text-sm text-cyan-400 hover:text-cyan-300 transition-colors">
                {item.state === 'problem' ? `Open ${tab.label}` : `Set up in ${tab.label}`} <ArrowRight className="w-3.5 h-3.5" />
              </Link>
            )}
          </div>
        )}
      </div>
    </li>
  );
}
