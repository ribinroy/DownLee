import { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Link } from 'react-router-dom';
import { Copy, FolderOpen, FolderPlus, Link2, Loader2, Search, Square, Trash2, X } from 'lucide-react';
import { browseLocal } from '../api';
import type { DuplicateCopy, DuplicateGroup, DuplicateScan } from '../api/duplicates';
import {
  useCancelDuplicateScan, useDeleteDuplicates, useDuplicateResults, useDuplicateStatus, useStartDuplicateScan,
} from '../hooks/useDuplicates';
import { useErrorToast, notify } from '../lib/notify';
import { ROUTES } from '../routes';
import {
  isLastKept, plural, preselect, scanPercent, selectionOf, skippedText, toggleCopy, type KeepRule,
} from '../utils/duplicates';
import { formatBytes, formatTime } from '../utils/format';
import { ConfirmDialog } from './ConfirmDialog';
import { FolderBrowser } from './FolderBrowser';
import { useLayoutContext } from './Layout';

const MB = 1024 * 1024;
const MIN_SIZES = [1, 10, 50, 100, 1024].map(n => n * MB);
const sizeLabel = (bytes: number) => (bytes >= 1024 * MB ? `${bytes / (1024 * MB)} GB` : `${Math.round(bytes / MB)} MB`);

const smallButton = 'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs bg-slate-700 text-slate-200 hover:bg-slate-600 disabled:opacity-50';

/** Settings → Storage: find files with identical content and delete the
 *  copies picked by hand. Nothing is ever deleted on its own. */
export function DuplicateFinder() {
  const { showSecured } = useLayoutContext();
  const status = useDuplicateStatus(showSecured);
  const cancel = useCancelDuplicateScan();
  useErrorToast(status.error, "Couldn't load the duplicate finder");
  useErrorToast(cancel.error, "Couldn't stop the scan");
  const scan = status.data?.scan ?? null;

  // A scan seen running that ends while this page is open is announced
  const watching = useRef<string | null>(null);
  useEffect(() => {
    if (scan?.running) {
      watching.current = scan.id;
    } else if (scan && watching.current === scan.id) {
      watching.current = null;
      if (scan.phase === 'failed') notify({ type: 'error', title: 'Duplicate scan failed', message: scan.error ?? undefined });
      else notify({
        type: 'success',
        title: scan.phase === 'cancelled' ? 'Scan stopped' : 'Scan finished',
        message: scan.found === null ? undefined : `${plural(scan.found, 'group')} of identical files`,
      });
    }
  }, [scan]);

  return (
    <section aria-label="Duplicate finder">
      <h3 className="flex items-center gap-2 text-white font-medium text-sm mb-1">
        <Copy className="w-4 h-4 text-cyan-400" /> Duplicate files
      </h3>
      <p className="text-sm text-slate-400 mb-4">
        Finds files with exactly the same content on this server's disks, whatever they are called. Every match is
        confirmed by reading both files completely, so large libraries take a while. You choose what to delete.
      </p>
      {scan?.phase === 'failed' && (
        <p className="text-sm text-red-300 mb-3 break-words">The last scan failed: {scan.error}</p>
      )}
      {!status.data ? (
        <p className="flex items-center gap-2 text-slate-400 text-sm">
          {status.isError ? 'The duplicate finder is not available right now.'
            : <><Loader2 className="w-4 h-4 animate-spin" /> Loading…</>}
        </p>
      ) : scan?.running ? (
        <Progress scan={scan} onCancel={() => cancel.mutate()} stopping={cancel.isPending} />
      ) : (
        <ScanForm
          defaults={status.data.defaults}
          lastFolders={scan?.folders.length ? scan.folders : null}
          minSize={scan?.min_size ?? status.data.default_min_size}
          again={!!scan}
          includeHidden={showSecured}
        />
      )}
      {scan && !scan.running && scan.phase !== 'failed' && (
        <Results key={`${scan.id}-${showSecured}`} scan={scan} includeHidden={showSecured} readonly={!!status.data?.readonly} />
      )}
    </section>
  );
}

function ScanForm({ defaults, lastFolders, minSize, again, includeHidden }: {
  defaults: { path: string; sources: string[] }[];
  lastFolders: string[] | null;
  minSize: number;
  again: boolean;
  includeHidden: boolean;
}) {
  const start = useStartDuplicateScan();
  useErrorToast(start.error, "Couldn't start the scan");
  const [browsing, setBrowsing] = useState(false);
  const [added, setAdded] = useState<string[]>([]);
  // null = untouched: the folders of the last scan, else DownLee's own
  const [picked, setPicked] = useState<string[] | null>(null);
  const [size, setSize] = useState(minSize);

  const sources = new Map(defaults.map(d => [d.path, d.sources.join(', ')]));
  const options = [...new Set([...defaults.map(d => d.path), ...(lastFolders ?? []), ...added])];
  const chosen = (picked ?? lastFolders ?? defaults.map(d => d.path)).filter(p => options.includes(p));
  const toggle = (path: string) =>
    setPicked(chosen.includes(path) ? chosen.filter(p => p !== path) : [...chosen, path]);
  const sizes = MIN_SIZES.includes(size) ? MIN_SIZES : [...MIN_SIZES, size].sort((a, b) => a - b);

  return (
    <div className="bg-slate-700/30 rounded-lg p-4">
      <div className="flex items-center justify-between gap-2 mb-2">
        <span className="text-sm text-slate-200">Folders to scan</span>
        <button type="button" className={smallButton} onClick={() => setBrowsing(true)}>
          <FolderPlus className="w-4 h-4" /> Add a folder
        </button>
      </div>
      <ul className="space-y-1 mb-4">
        {options.map(path => (
          <li key={path}>
            <label className="flex items-start gap-3 py-1.5 cursor-pointer">
              <input type="checkbox" checked={chosen.includes(path)} onChange={() => toggle(path)} className="mt-0.5 w-4 h-4 shrink-0 accent-cyan-500" />
              <span className="min-w-0">
                <span className="block text-sm text-slate-200 [overflow-wrap:anywhere]">{path}</span>
                <span className="block text-xs text-slate-500 break-words">{sources.get(path) ?? 'Added by hand'}</span>
              </span>
            </label>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-2 text-sm text-slate-300">
          Files of at least
          <select
            value={size}
            onChange={e => setSize(Number(e.target.value))}
            className="bg-slate-800 border border-slate-600 rounded-lg px-2 py-1.5 text-sm text-white"
          >
            {sizes.map(s => <option key={s} value={s}>{sizeLabel(s)}</option>)}
          </select>
        </label>
        <button
          type="button"
          disabled={!chosen.length || start.isPending}
          onClick={() => start.mutate({ folders: chosen, minSize: size, includeHidden })}
          className="w-full sm:w-auto sm:ml-auto flex items-center justify-center gap-2 px-4 py-2 rounded-lg text-sm bg-cyan-600 hover:bg-cyan-500 text-white disabled:opacity-50"
        >
          {start.isPending ? <Loader2 className="w-4 h-4 animate-spin" /> : <Search className="w-4 h-4" />}
          {again ? 'Scan again' : 'Find duplicates'}
        </button>
      </div>
      <FolderBrowser
        isOpen={browsing}
        onClose={() => setBrowsing(false)}
        onConfirm={paths => {
          setBrowsing(false);
          setAdded(a => [...a, ...paths]);
          setPicked([...new Set([...chosen, ...paths])]);
        }}
        browseFn={browseLocal}
        title="Add folders to scan"
        alreadyAdded={options}
      />
    </div>
  );
}

function Progress({ scan, onCancel, stopping }: { scan: DuplicateScan; onCancel: () => void; stopping: boolean }) {
  const percent = scanPercent(scan);
  const title = scan.phase === 'walking' ? 'Listing files'
    : scan.phase === 'comparing' ? 'Comparing files of the same size'
    : 'Reading possible duplicates completely';
  const detail = scan.phase === 'walking'
    ? `${plural(scan.seen_files, 'file')} in ${plural(scan.seen_dirs, 'folder')}`
    : scan.phase === 'comparing'
      ? `${scan.done_files.toLocaleString('en-US')} of ${plural(scan.total_files, 'file')}`
      : [
        `${formatBytes(scan.done_bytes)} of ${formatBytes(scan.total_bytes)}`,
        scan.speed ? `${formatBytes(scan.speed)}/s` : '',
        scan.eta ? `${formatTime(scan.eta)} left` : '',
        scan.found ? `${plural(scan.found, 'group')} so far` : '',
      ].filter(Boolean).join(' · ');
  return (
    <div className="bg-slate-700/30 rounded-lg p-4">
      <div className="flex items-start justify-between gap-3 mb-3">
        <div className="min-w-0">
          <div className="text-sm text-white">{title}</div>
          <div className="text-xs text-slate-400">{detail}</div>
        </div>
        <button type="button" onClick={onCancel} disabled={stopping} className={`${smallButton} shrink-0`}>
          <Square className="w-3 h-3" /> Stop
        </button>
      </div>
      <div
        role="progressbar" aria-label={title} aria-valuemin={0} aria-valuemax={100}
        aria-valuenow={percent === null ? undefined : Math.round(percent)}
        className="h-2 rounded-full bg-slate-700 overflow-hidden"
      >
        <div
          className={`h-full bg-cyan-500 transition-[width] ${percent === null ? 'w-1/3 animate-pulse motion-reduce:animate-none' : ''}`}
          style={percent === null ? undefined : { width: `${percent}%` }}
        />
      </div>
      <div className="mt-2 text-xs text-slate-500 truncate" title={scan.current ?? undefined}>{scan.current ?? '\u00a0'}</div>
      <p className="mt-2 text-xs text-slate-500">
        Runs on the server at low disk priority - you can leave this page. Stopping keeps what is confirmed so far.
      </p>
    </div>
  );
}

function Results({ scan, includeHidden, readonly }: { scan: DuplicateScan; includeHidden: boolean; readonly: boolean }) {
  const [typed, setTyped] = useState('');
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [confirming, setConfirming] = useState(false);
  const [browsing, setBrowsing] = useState(false);
  const [barHeight, setBarHeight] = useState(0);
  const results = useDuplicateResults(scan.id, search, includeHidden);
  const remove = useDeleteDuplicates();
  useErrorToast(results.error, "Couldn't load the duplicates");
  useErrorToast(remove.error, 'Delete failed');

  // A new filter starts a new selection: nothing off screen is ever ticked
  useEffect(() => {
    const timer = setTimeout(() => {
      if (typed.trim() === search) return;
      setSearch(typed.trim());
      setSelected(new Set());
    }, 300);
    return () => clearTimeout(timer);
  }, [typed, search]);

  const pages = results.data?.pages;
  const groups = useMemo(() => pages?.flatMap(p => p.groups) ?? [], [pages]);
  const totals = pages?.[pages.length - 1];
  const picked = selectionOf(groups, selected);
  const apply = (rule: KeepRule) => {
    const next = preselect(groups, rule);
    setSelected(next);
    if (!next.size) notify({ type: 'info', title: 'Nothing to select', message: 'No group shown has a copy to keep by that rule.' });
  };

  const runDelete = (permanent: boolean) => {
    setConfirming(false);
    if (!totals) return;
    remove.mutate({ scanId: totals.scan_id, paths: picked.paths, permanent, includeHidden }, {
      onSuccess: res => {
        setSelected(new Set());
        if (res.results.length) notify({
          type: 'success',
          title: permanent ? 'Deleted' : 'Moved to trash',
          message: permanent
            ? `${plural(res.results.length, 'file')} · ${formatBytes(res.freed)} freed`
            : `${plural(res.results.length, 'file')} · ${formatBytes(res.bytes)} is freed once the trash is emptied`,
        });
        if (res.errors.length) notify({
          type: 'error',
          title: `${plural(res.errors.length, 'file')} not deleted`,
          message: `${res.errors[0].path.split('/').pop()}: ${res.errors[0].error}${res.errors.length > 1 ? ` (and ${res.errors.length - 1} more)` : ''}`,
          duration: 8000,
        });
      },
    });
  };

  const skipped = skippedText(scan);
  return (
    <div className="mt-6" style={{ paddingBottom: picked.paths.length ? barHeight + 16 : 0 }}>
      <div className="mb-3">
        <div className="text-sm text-white">
          {!totals ? (results.isError ? "Couldn't load the results" : 'Loading the results…')
            : totals.total === 0 ? (search ? 'No duplicates match the filter' : 'No duplicates found')
            : <>{formatBytes(totals.reclaimable)} could be freed · {plural(totals.total, 'group')}, {plural(totals.files, 'file')}</>}
        </div>
        <div className="text-xs text-slate-500">
          {scan.phase === 'cancelled' && 'The scan was stopped early, so there may be more. '}
          {scan.finished_at && `Scanned ${new Date(scan.finished_at * 1000).toLocaleString()}. `}
          {skipped && `Left out: ${skipped}.`}
        </div>
      </div>

      {(!!totals?.total || !!search || !!typed) && (
        <div className="flex flex-wrap items-center gap-2 mb-3">
          <input
            type="search" value={typed} onChange={e => setTyped(e.target.value)}
            placeholder="Filter by name or folder" aria-label="Filter duplicates"
            className="w-full sm:w-64 bg-slate-800 border border-slate-600 rounded-lg px-3 py-1.5 text-sm text-white placeholder-slate-500"
          />
          {!readonly && groups.length > 0 && (
            <div role="group" aria-label="Select in the groups shown" className="flex flex-wrap items-center gap-2">
              <span className="text-xs text-slate-400">Select all but</span>
              <button type="button" className={smallButton} onClick={() => apply({ keep: 'oldest' })}>the oldest</button>
              <button type="button" className={smallButton} onClick={() => apply({ keep: 'newest' })}>the newest</button>
              <button type="button" className={smallButton} onClick={() => setBrowsing(true)}>those in a folder…</button>
            </div>
          )}
        </div>
      )}

      <ul className="space-y-3">
        {groups.map(group => (
          <GroupCard key={group.id} group={group} selected={selected} readonly={readonly || remove.isPending}
            onToggle={copy => setSelected(toggleCopy(group, copy, selected))} />
        ))}
      </ul>
      {results.hasNextPage && totals && (
        <button type="button" onClick={() => results.fetchNextPage()} disabled={results.isFetchingNextPage} className={`${smallButton} mx-auto mt-4`}>
          {results.isFetchingNextPage && <Loader2 className="w-3 h-3 animate-spin" />}
          Show more ({groups.length} of {totals.total})
        </button>
      )}

      <SelectionBar
        count={picked.paths.length} bytes={picked.bytes} busy={remove.isPending}
        onClear={() => setSelected(new Set())} onDelete={() => setConfirming(true)} onHeight={setBarHeight}
      />
      <FolderBrowser
        isOpen={browsing}
        onClose={() => setBrowsing(false)}
        onConfirm={paths => { setBrowsing(false); if (paths[0]) apply({ keep: 'folder', path: paths[0] }); }}
        browseFn={browseLocal}
        singleSelect
        title="Keep the copies in this folder"
      />
      <ConfirmDialog
        isOpen={confirming}
        title={`Delete ${plural(picked.paths.length, 'duplicate')}?`}
        message={`${formatBytes(picked.bytes)} in ${plural(picked.groups, 'group')}. At least one copy of each file stays.\n\n`
          + 'Files in the trash still take up space until the trash is emptied. Deleting permanently frees it now and cannot be undone.'}
        confirmText="Move to trash"
        extraActionText="Delete permanently"
        onConfirm={() => runDelete(false)}
        onExtraAction={() => runDelete(true)}
        onCancel={() => setConfirming(false)}
      />
    </div>
  );
}

function GroupCard({ group, selected, readonly, onToggle }: {
  group: DuplicateGroup;
  selected: ReadonlySet<string>;
  readonly: boolean;
  onToggle: (copy: DuplicateCopy) => void;
}) {
  return (
    <li className="bg-slate-700/30 rounded-lg p-3 sm:p-4">
      <div className="text-xs text-slate-400 mb-2">
        <span className="text-slate-200">{plural(group.copies.length, 'copy', 'copies')}</span> of {formatBytes(group.size)}
        {' · '}{group.reclaimable ? `${formatBytes(group.reclaimable)} could be freed` : 'nothing to free (hard links)'}
      </div>
      <ul className="space-y-1">
        {group.copies.map(copy => {
          const last = isLastKept(group, copy, selected);
          const ticked = selected.has(copy.path);
          const why = !copy.deletable ? 'Hard-linked: deleting this name frees no space'
            : last ? 'One copy has to stay' : undefined;
          return (
            <li key={copy.path} className={`flex items-start gap-1 rounded-md ${ticked ? 'bg-red-500/10' : ''}`}>
              <label className={`flex flex-1 min-w-0 items-start gap-3 px-2 py-2 ${why ? '' : 'cursor-pointer'}`} title={why}>
                <input
                  type="checkbox" checked={ticked} disabled={readonly || !!why} onChange={() => onToggle(copy)}
                  aria-label={`Delete ${copy.path}`} className="mt-0.5 w-4 h-4 shrink-0 accent-red-500 disabled:opacity-40"
                />
                <span className="min-w-0">
                  <span className={`block text-sm [overflow-wrap:anywhere] ${ticked ? 'text-red-200 line-through' : 'text-slate-200'}`}>{copy.name}</span>
                  <span className="block text-xs text-slate-500 [overflow-wrap:anywhere]">{copy.folder}</span>
                  <span className="block text-xs text-slate-500">
                    {copy.modified ? new Date(copy.modified).toLocaleString() : 'No date'} · {formatBytes(group.size)}
                  </span>
                  {!copy.deletable && (
                    <span className="flex items-start gap-1 text-xs text-amber-300/80 [overflow-wrap:anywhere]" title={copy.links.join('\n')}>
                      <Link2 className="w-3 h-3 mt-0.5 shrink-0" /> {copy.link_count} hard links - deleting one frees no space
                    </span>
                  )}
                </span>
              </label>
              <Link
                to={`${ROUTES.FILES}?path=${encodeURIComponent(copy.folder)}&select=${encodeURIComponent(copy.path)}`}
                aria-label={`Open ${copy.path} in the file explorer`} title="Open in the file explorer"
                className="p-2.5 text-slate-400 hover:text-white shrink-0"
              >
                <FolderOpen className="w-4 h-4" />
              </Link>
            </li>
          );
        })}
      </ul>
    </li>
  );
}

/** Floats over the page while something is ticked; the list pads its end by
 *  the bar's height. Stays mounted so it can fade, showing its last count. */
function SelectionBar({ count, bytes, busy, onClear, onDelete, onHeight }: {
  count: number;
  bytes: number;
  busy: boolean;
  onClear: () => void;
  onDelete: () => void;
  onHeight: (height: number) => void;
}) {
  const [last, setLast] = useState({ count, bytes });
  if (count && (last.count !== count || last.bytes !== bytes)) setLast({ count, bytes });
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current) return;
    const observer = new ResizeObserver(([entry]) => onHeight(entry.target.clientHeight));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [onHeight]);
  const open = count > 0;
  // Right margin on a phone: the app's + button lives in that corner
  return createPortal(
    <div
      ref={ref} inert={!open} data-testid="duplicate-selection"
      className={`fixed z-30 bottom-4 left-3 right-20 sm:left-1/2 sm:right-auto sm:-translate-x-1/2 flex flex-wrap items-center gap-2 px-3 py-2 rounded-xl bg-slate-800 border border-slate-600 shadow-xl transition-[opacity,translate] duration-200 motion-reduce:transition-none ${open ? '' : 'opacity-0 translate-y-3 pointer-events-none'}`}
    >
      <span className="text-sm text-slate-200 mr-auto">{plural(last.count, 'file')} · {formatBytes(last.bytes)}</span>
      <button type="button" onClick={onClear} disabled={busy} aria-label="Clear the selection" className="p-1.5 text-slate-400 hover:text-white">
        <X className="w-4 h-4" />
      </button>
      <button
        type="button" onClick={onDelete} disabled={busy}
        className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm bg-red-600 hover:bg-red-500 text-white disabled:opacity-50"
      >
        {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Trash2 className="w-4 h-4" />}
        {busy ? 'Deleting…' : 'Delete…'}
      </button>
    </div>,
    document.body,
  );
}
