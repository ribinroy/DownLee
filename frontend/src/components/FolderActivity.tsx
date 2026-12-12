import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Clock, Download as DownloadIcon, ExternalLink, FolderOpen, Loader2, Search, Shuffle, SkipForward, Square } from 'lucide-react';
import type { FolderJob, ThemeHistoryFilter, ThemeRecord } from '../api';
import { useFolderActivity, useRefetchTheme, useStopFolderJobs, useThemeHistory } from '../hooks/useSettings';
import { useErrorToast, notify } from '../lib/notify';
import { formatBytes } from '../utils/format';
import { ago, baseName, clockTime, describeClip, describeJob, describeTheme, downloadLink, type JobTone } from '../utils/folderOptions';
import { ThemePickerModal } from './ThemePickerModal';
import { ThemePlayButton } from './ThemePlayButton';

const TONE: Record<JobTone, string> = {
  ok: 'text-emerald-400',
  muted: 'text-slate-400',
  warn: 'text-amber-400',
  error: 'text-red-400',
  running: 'text-cyan-400',
};

const FILTERS: { id: ThemeHistoryFilter; label: string }[] = [
  { id: '', label: 'All' },
  { id: 'done', label: 'Saved' },
  { id: 'failed', label: 'Not found' },
  { id: 'running', label: 'In progress' },
];

const PAGE = 50;

/** Ticks once a second while something runs, so "0:42" counts up. */
function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [active]);
  return now;
}

const isoSeconds = (iso: string | null) => (iso ? Date.parse(iso) / 1000 : undefined);

/**
 * Settings → Folders → Activity. On top, the worker right now - the fetch or
 * folder organising running and what waits behind it (in memory). Below,
 * every theme fetched, from the `theme_downloads` table: when, which folder,
 * the YouTube video taken, how it went, and the download it belongs to.
 * Any row can be given a different song (picker) or the next search result.
 */
export function FolderActivity() {
  const activity = useFolderActivity();
  const [filter, setFilter] = useState<ThemeHistoryFilter>('');
  const [search, setSearch] = useState('');
  const [debounced, setDebounced] = useState('');
  const [limit, setLimit] = useState(PAGE);
  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(search.trim()), 300);
    return () => window.clearTimeout(t);
  }, [search]);
  const live = !!(activity.data?.current || activity.data?.queued.length);
  const history = useThemeHistory(limit, filter, debounced, live);
  const again = useRefetchTheme();
  const [picking, setPicking] = useState<ThemeRecord | null>(null);
  useErrorToast(activity.error, 'Could not load the activity');
  useErrorToast(history.error, 'Could not load the theme history');
  useErrorToast(again.error, 'Could not fetch the theme again');
  const stop = useStopFolderJobs();
  useErrorToast(stop.error, 'Could not stop');
  const stopAll = () => stop.mutate(undefined, {
    onSuccess: res => notify({
      type: 'info', title: 'Stopped',
      message: [res.stopped && 'the running fetch', res.cancelled && `${res.cancelled} waiting`].filter(Boolean).join(' and ') || 'Nothing was running',
    }),
  });
  const now = useNow(live || items_running(history.data?.items));

  const data = activity.data;
  const running = data?.running ?? (data?.current ? [data.current] : []);
  // Theme fetches are rows of the history below; only organising is shown here
  const runningThemes = running.filter(j => j.kind === 'theme').length;
  const runningOther = running.filter(j => j.kind !== 'theme');
  const organised = (data?.recent ?? []).filter(j => j.kind === 'organize');
  const items = history.data?.items ?? [];
  // Waiting theme jobs live only in the worker's memory: shown as rows above
  // the history when the filter and search would let them through
  const q = debounced.toLowerCase();
  const waiting = (filter === '' || filter === 'running')
    ? (data?.queued ?? []).filter(j => j.kind === 'theme' && (!q || (j.target ?? '').toLowerCase().includes(q)))
    : [];
  const total = history.data?.total ?? 0;

  const next = (record: ThemeRecord) => again.mutate({ target: { path: record.movie_dir } }, {
    onSuccess: res => notify({
      type: 'info', title: res.started ? 'Fetching the next result' : 'Already queued', message: baseName(record.movie_dir),
    }),
  });

  return (
    <>
      {/* Now */}
      <div className="bg-slate-700/30 rounded-lg p-4 mb-4">
        <div className="flex items-center gap-2 mb-2">
          <h3 className="text-white font-medium text-sm">Now</h3>
          {live && (
            <button
              type="button"
              onClick={stopAll}
              disabled={stop.isPending}
              className="ml-auto flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs bg-red-500/15 text-red-300 hover:bg-red-500/25 disabled:opacity-50"
              title="Stop the running fetch and drop everything waiting"
            >
              {stop.isPending ? <Loader2 className="w-3 h-3 animate-spin" /> : <Square className="w-3 h-3 fill-current" />}
              Stop{running.length + (data?.queued.length ?? 0) > 1 ? ` all (${running.length + (data?.queued.length ?? 0)})` : ''}
            </button>
          )}
        </div>
        {runningOther.map(job => (
          <div key={job.id ?? job.target} className="rounded-lg bg-cyan-500/10 border border-cyan-500/30 px-3 py-2 mb-1.5">
            <div className="flex items-center gap-2 text-sm text-cyan-200 min-w-0">
              <Loader2 className="w-4 h-4 animate-spin shrink-0" />
              <span className="truncate">{jobTitle(job)}</span>
              <span className="ml-auto text-xs text-cyan-300/80 shrink-0">
                {clockTime(now / 1000 - (job.started_at ?? now / 1000))}
              </span>
            </div>
          </div>
        ))}
        {(runningThemes > 0 || !!data?.queued.length) && (
          <p className="flex items-center gap-2 text-xs text-cyan-300">
            {runningThemes > 0 && <Loader2 className="w-3 h-3 animate-spin" />}
            {[runningThemes && `${runningThemes} fetching`, data?.queued.length && `${data.queued.length} waiting`]
              .filter(Boolean).join(' · ')} - listed at the top of Theme songs
          </p>
        )}
        {!running.length && !data?.queued.length && <p className="text-xs text-slate-500">Nothing running.</p>}
        {!!organised.length && (
          <div className="mt-3">
            <div className="text-xs text-slate-500 mb-1">Folders organised (since the server started)</div>
            <ul className="space-y-0.5">
              {organised.map(job => {
                const { label, tone } = describeJob(job);
                return (
                  <li key={job.id} className="flex items-center gap-2 text-xs min-w-0">
                    <FolderOpen className="w-3 h-3 text-slate-500 shrink-0" />
                    <span className="text-slate-300 truncate" title={job.target}>{job.target}</span>
                    <span className={`shrink-0 ${TONE[tone]}`}>{label}</span>
                    <span className="text-slate-600 shrink-0 ml-auto">{ago(job.finished_at)}</span>
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </div>

      {/* History */}
      <div className="bg-slate-700/30 rounded-lg p-4">
        <div className="flex flex-wrap items-center gap-2 mb-3">
          <h3 className="text-white font-medium text-sm mr-auto">
            Theme songs {history.data && <span className="text-slate-500 font-normal">({total})</span>}
          </h3>
          <div className="flex gap-1">
            {FILTERS.map(f => (
              <button key={f.id} onClick={() => { setFilter(f.id); setLimit(PAGE); }}
                      className={`px-2 py-1 rounded-md text-xs ${filter === f.id ? 'bg-cyan-600 text-white' : 'bg-slate-700 text-slate-300 hover:bg-slate-600'}`}>
                {f.label}
              </button>
            ))}
          </div>
          <div className="relative w-full sm:w-48">
            <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2 top-1/2 -translate-y-1/2" />
            <input value={search} onChange={e => { setSearch(e.target.value); setLimit(PAGE); }} placeholder="Search"
                   aria-label="Search theme history"
                   className="w-full bg-slate-900/60 border border-slate-700 rounded-md pl-7 pr-2 py-1 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-cyan-500" />
          </div>
        </div>

        {history.isLoading && <div className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="w-4 h-4 animate-spin" /> Loading…</div>}
        {history.isSuccess && !items.length && !waiting.length && (
          <p className="text-xs text-slate-500">{debounced || filter ? 'Nothing matches.' : 'No theme fetched yet.'}</p>
        )}

        {!!(items.length || waiting.length) && (
          <div>
            {/* Fixed layout: the columns share the width and long names
                truncate, so the table never scrolls sideways. Narrower screens
                fold When, Song and Download under the movie. */}
            <table className="w-full table-fixed text-xs">
              <thead className="text-slate-500 text-left">
                <tr className="border-b border-slate-700/60">
                  <th className="hidden sm:table-cell w-20 font-normal py-1.5 pr-3">When</th>
                  <th className="font-normal py-1.5 pr-3">Movie</th>
                  <th className="hidden md:table-cell font-normal py-1.5 pr-3">Song</th>
                  <th className="w-32 font-normal py-1.5 pr-3">Status</th>
                  <th className="hidden lg:table-cell font-normal py-1.5 pr-3">Download</th>
                  <th className="w-24 py-1.5"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-700/40">
                {waiting.map((job, i) => <WaitingRow key={`w${job.id}`} job={job} place={i + 1} />)}
                {items.map(r => (
                  <HistoryRow key={r.id} record={r} busy={again.isPending} now={now}
                              onPick={() => setPicking(r)} onNext={() => next(r)} />
                ))}
              </tbody>
            </table>
          </div>
        )}
        {items.length < total && (
          <button onClick={() => setLimit(l => l + PAGE)} disabled={history.isFetching}
                  className="mt-3 text-xs text-cyan-400 hover:text-cyan-300 disabled:opacity-50">
            {history.isFetching ? 'Loading…' : `Show more (${total - items.length} older)`}
          </button>
        )}
      </div>

      {picking && (
        <ThemePickerModal
          target={picking.download_id ? { download_id: picking.download_id } : { path: picking.movie_dir }}
          title={baseName(picking.movie_dir)}
          current={picking.status === 'done' ? picking : null}
          onClose={() => setPicking(null)}
        />
      )}
    </>
  );
}

function jobTitle(job: FolderJob) {
  if (job.kind === 'organize') return `Organising ${job.target}`;
  if (job.url) return `Chosen theme for ${baseName(job.target)}`;
  return `${job.force ? 'Fetching again' : 'Theme for'} ${baseName(job.target)}`;
}

function HistoryRow({ record: r, busy, now, onPick, onNext }: {
  record: ThemeRecord; busy: boolean; now: number; onPick: () => void; onNext: () => void;
}) {
  const fetching = r.status === 'running';
  const { label, tone } = describeTheme(r);
  const when = r.finished_at || r.started_at;
  const started = isoSeconds(r.started_at);
  const finished = isoSeconds(r.finished_at);
  return (
    <tr className={`align-top ${fetching ? 'bg-cyan-500/5' : ''}`}>
      <td className="hidden sm:table-cell py-2 pr-3 whitespace-nowrap text-slate-400" title={when ? new Date(when).toLocaleString() : ''}>
        {ago(isoSeconds(when))}
      </td>
      <td className="py-2 pr-3">
        <div className="text-slate-200 truncate" title={r.movie_dir}>{baseName(r.movie_dir)}</div>
        <div className="text-[11px] text-slate-500 truncate">
          <span className="sm:hidden">{ago(isoSeconds(when))} · </span>
          <Link to={`/files?path=${encodeURIComponent(r.movie_dir)}`} className="hover:text-cyan-400">Open folder</Link>
        </div>
        <div className="md:hidden mt-1"><Song record={r} /></div>
        {r.download && <div className="lg:hidden mt-1"><DownloadLink download={r.download} /></div>}
      </td>
      <td className="hidden md:table-cell py-2 pr-3">
        <Song record={r} />
      </td>
      <td className="py-2 pr-3">
        {fetching ? (
          <span className="inline-flex items-center gap-1 text-cyan-300">
            <Loader2 className="w-3 h-3 animate-spin shrink-0" />
            Fetching {clockTime(Math.max(0, now / 1000 - (started ?? now / 1000)))}
          </span>
        ) : <span className={TONE[tone]}>{label}</span>}
        {!fetching && started && finished && <div className="text-[11px] text-slate-500">took {clockTime(finished - started)}</div>}
        {r.forced && <div className="text-[11px] text-slate-500">by hand</div>}
        {r.error && r.status !== 'done' && (
          <details className="text-[11px] text-slate-500">
            <summary className="cursor-pointer hover:text-slate-300">why</summary>
            <pre className="whitespace-pre-wrap break-words max-h-32 overflow-y-auto">{r.error}</pre>
          </details>
        )}
      </td>
      <td className="hidden lg:table-cell py-2 pr-3">
        {r.download ? <DownloadLink download={r.download} /> : <span className="text-slate-600">-</span>}
      </td>
      <td className="py-2 whitespace-nowrap text-right">
        {r.status === 'done' && <ThemePlayButton movieDir={r.movie_dir} version={r.id} title={baseName(r.movie_dir)} />}
        <button onClick={onPick} title="Pick a different song"
                aria-label={`Pick a different theme for ${baseName(r.movie_dir)}`}
                className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-600">
          <Shuffle className="w-3.5 h-3.5" />
        </button>
        <button onClick={onNext} disabled={busy || r.status === 'running'} title="Take the next search result"
                aria-label={`Fetch the next theme for ${baseName(r.movie_dir)}`}
                className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-600 disabled:opacity-40">
          <SkipForward className="w-3.5 h-3.5" />
        </button>
      </td>
    </tr>
  );
}


function Song({ record: r }: { record: ThemeRecord }) {
  return (
    <>
      {r.video?.url ? (
        <a href={r.video.url} target="_blank" rel="noreferrer"
           className="text-cyan-400 hover:text-cyan-300 flex items-center gap-1 min-w-0" title={r.video.title ?? r.video.url}>
          <span className="truncate">{r.video.title || r.video.url}</span>
          <ExternalLink className="w-3 h-3 shrink-0" />
        </a>
      ) : <span className="text-slate-600 hidden md:inline">-</span>}
      <div className="text-[11px] text-slate-500 truncate">
        {[r.video?.channel, clockTime(r.video?.duration), r.size ? formatBytes(r.size) : null].filter(Boolean).join(' · ')}
      </div>
      {r.status === 'done' && describeClip(r) && (
        <div className={`text-[11px] truncate ${r.clip_from === 'most_replayed' ? 'text-violet-300/80' : 'text-slate-500'}`}
             title={r.clip_from === 'most_replayed'
               ? "Starts at the 1:30 YouTube viewers replay most (the video's “Most replayed” graph)"
               : 'No “Most replayed” graph for this video - starts at the top'}>
          {describeClip(r)}
        </div>
      )}
      {r.query && !r.video?.url && <div className="text-[11px] text-slate-500 truncate">“{r.query}”</div>}
    </>
  );
}

function DownloadLink({ download }: { download: NonNullable<ThemeRecord['download']> }) {
  return (
    <Link to={downloadLink(download.file)} title={download.file}
          className={`flex items-center gap-1 min-w-0 ${download.deleted ? 'text-slate-500 line-through' : 'text-cyan-400 hover:text-cyan-300'}`}>
      <DownloadIcon className="w-3 h-3 shrink-0" />
      <span className="truncate">#{download.id} {download.file}</span>
    </Link>
  );
}

function items_running(items?: ThemeRecord[]) {
  return !!items?.some(r => r.status === 'running');
}

function WaitingRow({ job, place }: { job: FolderJob; place: number }) {
  const name = baseName(job.target ?? '');
  return (
    <tr className="align-top">
      <td className="hidden sm:table-cell py-2 pr-3 whitespace-nowrap text-slate-400">{ago(job.queued_at)}</td>
      <td className="py-2 pr-3">
        <div className="text-slate-200 truncate" title={job.target ?? ''}>{name}</div>
        {job.target && (
          <div className="text-[11px] text-slate-500 truncate">
            <Link to={`/files?path=${encodeURIComponent(job.target)}`} className="hover:text-cyan-400">Open folder</Link>
          </div>
        )}
      </td>
      <td className="hidden md:table-cell py-2 pr-3 text-[11px] text-slate-500 truncate">
        {job.url ? <a href={job.url} target="_blank" rel="noreferrer" className="text-cyan-400 hover:text-cyan-300">{job.url}</a> : '-'}
      </td>
      <td className="py-2 pr-3">
        <span className="inline-flex items-center gap-1 text-slate-400"><Clock className="w-3 h-3 shrink-0" />Waiting · #{place}</span>
        {(job.force || job.url) && <div className="text-[11px] text-slate-500">by hand</div>}
      </td>
      <td className="hidden lg:table-cell py-2 pr-3 text-slate-600">-</td>
      <td className="py-2" />
    </tr>
  );
}
