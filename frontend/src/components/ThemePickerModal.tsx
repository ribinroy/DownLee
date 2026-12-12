import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { ExternalLink, Link2, Loader2, Music, Search, SkipForward, X } from 'lucide-react';
import type { ThemeRecord, ThemeTarget } from '../api';
import { useRefetchTheme, useSearchThemes } from '../hooks/useSettings';
import { notify, useErrorToast } from '../lib/notify';
import { clockTime } from '../utils/folderOptions';

/**
 * Pick a movie's theme song by hand: the YouTube results for its search (the
 * query editable), a field for any link yt-dlp can read, or "next result" -
 * the automatic pick, skipping every video taken for this movie before.
 * The chosen one replaces `theme.mp3` once it has downloaded.
 */
export function ThemePickerModal({ target, title, current, onClose }: {
  target: ThemeTarget;
  title: string;
  current?: ThemeRecord | null;
  onClose: () => void;
}) {
  const search = useSearchThemes();
  const pick = useRefetchTheme();
  const [query, setQuery] = useState('');
  const [link, setLink] = useState('');
  useErrorToast(search.error, "Couldn't search YouTube");
  useErrorToast(pick.error, "Couldn't change the theme");

  // Search once on open with the query the automatic fetch uses
  const targetKey = JSON.stringify(target);
  useEffect(() => {
    search.mutate({ target }, { onSuccess: res => setQuery(res.query) });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [targetKey]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const choose = (url?: string) => pick.mutate({ target, url }, {
    onSuccess: res => {
      notify({
        type: 'info',
        title: res.started ? (url ? 'Fetching the chosen theme' : 'Fetching the next result') : 'A theme fetch is already waiting',
        message: title,
      });
      if (res.started) onClose();
    },
  });

  const runSearch = (e?: React.FormEvent) => {
    e?.preventDefault();
    if (query.trim()) search.mutate({ target, query: query.trim() });
  };
  const validLink = /^https?:\/\/\S+$/i.test(link.trim());
  const results = search.data?.results ?? [];

  return createPortal(
    <div className="fixed inset-0 z-[110] flex items-end sm:items-center justify-center bg-black/60 backdrop-blur-sm p-0 sm:p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="theme-picker-title"
        onClick={e => e.stopPropagation()}
        className="w-full sm:max-w-xl max-h-[88dvh] flex flex-col bg-slate-800 border border-slate-700 rounded-t-2xl sm:rounded-2xl shadow-2xl pb-[env(safe-area-inset-bottom)]"
      >
        <div className="shrink-0 flex items-start gap-3 px-4 pt-4 pb-3 border-b border-slate-700/60">
          <Music className="w-5 h-5 text-cyan-400 shrink-0 mt-0.5" />
          <div className="flex-1 min-w-0">
            <h2 id="theme-picker-title" className="text-white font-medium truncate">Theme for {title}</h2>
            <p className="text-xs text-slate-400 truncate">
              {current?.status === 'done' && current.video?.url ? (
                <>Now: <a href={current.video.url} target="_blank" rel="noreferrer" className="text-cyan-400 hover:text-cyan-300">
                  {current.video.title || current.video.url}</a></>
              ) : 'No theme yet'}
            </p>
          </div>
          <button onClick={onClose} className="p-1 rounded-lg text-slate-400 hover:text-white hover:bg-slate-700" aria-label="Close">
            <X className="w-5 h-5" />
          </button>
        </div>

        <form onSubmit={runSearch} className="shrink-0 flex gap-2 px-4 pt-3">
          <input
            value={query}
            onChange={e => setQuery(e.target.value)}
            placeholder="Search YouTube"
            aria-label="Search YouTube"
            className="flex-1 min-w-0 bg-slate-900/60 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-cyan-500"
          />
          <button type="submit" disabled={search.isPending || !query.trim()}
                  className="px-3 py-2 rounded-lg bg-slate-700 hover:bg-slate-600 text-white text-sm disabled:opacity-50" aria-label="Search">
            {search.isPending ? <Loader2 className="w-4 h-4 animate-spin" /> : <Search className="w-4 h-4" />}
          </button>
        </form>

        <div className="flex-1 min-h-0 overflow-y-auto px-4 py-3">
          {search.isPending && !results.length && (
            <div className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="w-4 h-4 animate-spin" /> Searching…</div>
          )}
          {!search.isPending && search.isSuccess && !results.length && (
            <p className="text-sm text-slate-500">No results - try other words, or paste a link below.</p>
          )}
          <ul className="space-y-1">
            {results.map(r => {
              const isCurrent = !!r.id && r.id === current?.video?.id;
              return (
                <li key={r.url} className="flex items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-slate-700/40">
                  <div className="flex-1 min-w-0">
                    <div className="text-sm text-slate-200 truncate" title={r.title ?? r.url}>{r.title || r.url}</div>
                    <div className="text-xs text-slate-500 truncate">
                      {[r.channel, clockTime(r.duration)].filter(Boolean).join(' · ')}
                      {isCurrent && <span className="text-emerald-400"> · current theme</span>}
                    </div>
                  </div>
                  <a href={r.url} target="_blank" rel="noreferrer" title="Listen on YouTube"
                     className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-600 shrink-0">
                    <ExternalLink className="w-4 h-4" />
                  </a>
                  <button
                    onClick={() => choose(r.url)}
                    disabled={pick.isPending || isCurrent}
                    className="px-2.5 py-1 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-xs disabled:opacity-40 shrink-0"
                  >
                    Use
                  </button>
                </li>
              );
            })}
          </ul>
        </div>

        <div className="shrink-0 border-t border-slate-700/60 px-4 py-3 space-y-2">
          <div className="flex gap-2">
            <div className="relative flex-1 min-w-0">
              <Link2 className="w-4 h-4 text-slate-500 absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                value={link}
                onChange={e => setLink(e.target.value)}
                placeholder="Or paste a link (YouTube, SoundCloud, …)"
                aria-label="Theme link"
                className="w-full bg-slate-900/60 border border-slate-700 rounded-lg pl-8 pr-3 py-2 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-cyan-500"
              />
            </div>
            <button onClick={() => choose(link.trim())} disabled={!validLink || pick.isPending}
                    className="px-3 py-2 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-sm disabled:opacity-40 shrink-0">
              Use link
            </button>
          </div>
          <button onClick={() => choose()} disabled={pick.isPending}
                  className="flex items-center gap-1.5 text-xs text-slate-400 hover:text-white disabled:opacity-50">
            <SkipForward className="w-3.5 h-3.5" /> Just take the next search result (skips every song used before)
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
