import { useEffect, useLayoutEffect, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Search, Download, Loader2, X } from 'lucide-react';
import { useLayoutContext } from '../components/Layout';
import { DownloadItem } from '../components/DownloadItem';
import type { SortBy, SortOrder, DownloadFilter } from '../api';
import { useErrorToast } from '../lib/notify';

export function DownloadsPage() {
  const {
    downloads, totalResults, loading, loadingMore, error,
    search, setSearch, debouncedSearch,
    sortBy, setSortBy, sortOrder, setSortOrder,
    authors, selectedAuthor, setSelectedAuthor,
    filter, setFilter,
    loadMore, onRetry, onStop, onPause, onResume, onDelete, showSecured, downloadsScroll,
  } = useLayoutContext();
  useErrorToast(error, "Couldn't load downloads");

  const searchRef = useRef<HTMLInputElement>(null);

  // Focus search on mount - without scrolling up to it, which would undo the
  // restored position below
  useEffect(() => {
    searchRef.current?.focus({ preventScroll: true });
  }, []);

  // `/?q=<text>` opens the list searched for it (a link to one download,
  // e.g. from the theme history); the parameter is dropped once applied
  const [params, setParams] = useSearchParams();
  const linkedQuery = params.get('q');
  useEffect(() => {
    if (linkedQuery === null) return;
    setSearch(linkedQuery);
    setParams(p => { const next = new URLSearchParams(p); next.delete('q'); return next; }, { replace: true });
  }, [linkedQuery, setSearch, setParams]);

  // Coming back from another page (a folder opened from a row, settings, ...)
  // returns to where the list was left. The rows are still loaded - Layout
  // holds the query - so the height is there at once. A `?q=` link is a new
  // search and starts at the top. The cleanup reads the position while the
  // list is still in the DOM, before a shorter page can clamp it.
  const freshSearch = useRef(linkedQuery !== null);
  useLayoutEffect(() => {
    window.scrollTo(0, freshSearch.current ? 0 : downloadsScroll.current);
    return () => { downloadsScroll.current = window.scrollY; };
  }, [downloadsScroll]);

  // Scroll to load more
  useEffect(() => {
    const handleScroll = () => {
      const scrollTop = window.scrollY;
      const scrollHeight = document.documentElement.scrollHeight;
      const clientHeight = window.innerHeight;
      if (scrollHeight - scrollTop - clientHeight < 300) {
        loadMore();
      }
    };
    window.addEventListener('scroll', handleScroll);
    return () => window.removeEventListener('scroll', handleScroll);
  }, [loadMore]);

  return (
    <>
      <div className="max-w-7xl mx-auto px-3 sm:px-4 pt-2 sm:pt-4 pb-24 w-full">
        {/* Search and Sort */}
        <div className="flex flex-col sm:flex-row sm:items-center gap-3 mb-4 sm:mb-6">
          {/* Sort and Author filter - mobile */}
          <div className="flex items-center justify-end gap-1.5 sm:gap-2 sm:hidden">
            <select
              value={filter}
              onChange={(e) => setFilter(e.target.value as DownloadFilter)}
              title="Show"
              className="bg-slate-800/50 border border-slate-700 rounded-lg py-1.5 px-2 text-xs text-white focus:outline-none focus:border-cyan-500 transition-colors cursor-pointer"
            >
              <option value="all">All</option>
              <option value="on_disk">On disk</option>
            </select>
            {authors.length > 1 && (
              <select
                value={selectedAuthor}
                onChange={(e) => setSelectedAuthor(e.target.value)}
                className="bg-slate-800/50 border border-slate-700 rounded-lg py-1.5 px-2 text-xs text-white focus:outline-none focus:border-cyan-500 transition-colors cursor-pointer"
              >
                <option value="">All authors</option>
                {authors.map(a => {
                  const colonIdx = a.lastIndexOf(':');
                  const label = colonIdx > 0 && colonIdx < a.length - 1 ? a.substring(0, colonIdx) : a;
                  return <option key={a} value={a}>{label}</option>;
                })}
              </select>
            )}
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as SortBy)}
              className="bg-slate-800/50 border border-slate-700 rounded-lg py-1.5 px-2 text-xs text-white focus:outline-none focus:border-cyan-500 transition-colors cursor-pointer"
            >
              <option value="created_at">Date</option>
              <option value="file">Name</option>
              <option value="status">Status</option>
              <option value="progress">Progress</option>
            </select>
            <select
              value={sortOrder}
              onChange={(e) => setSortOrder(e.target.value as SortOrder)}
              className="bg-slate-800/50 border border-slate-700 rounded-lg py-1.5 px-2 text-xs text-white focus:outline-none focus:border-cyan-500 transition-colors cursor-pointer"
            >
              <option value="desc">Desc</option>
              <option value="asc">Asc</option>
            </select>
          </div>

          {/* Search */}
          <div className="relative flex-1">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
            <input
              ref={searchRef}
              type="text"
              placeholder="Search..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="w-full bg-slate-800/50 border border-slate-700 rounded-lg py-2 pl-9 pr-16 sm:pr-20 text-sm text-white placeholder-slate-400 focus:outline-none focus:border-cyan-500 transition-colors"
            />
            <div className="absolute right-3 top-1/2 -translate-y-1/2 flex items-center gap-2">
              {debouncedSearch && (
                <>
                  <span className="hidden sm:inline text-xs text-slate-500">
                    {totalResults} result{totalResults !== 1 ? 's' : ''}
                  </span>
                  <button
                    onClick={() => setSearch('')}
                    className="p-0.5 hover:bg-slate-700/50 rounded transition-colors"
                  >
                    <X className="w-4 h-4 text-slate-400 hover:text-white" />
                  </button>
                </>
              )}
            </div>
          </div>

          {/* Author filter, Sort - desktop */}
          <div className="hidden sm:flex items-center gap-2">
            <select
              value={filter}
              onChange={(e) => setFilter(e.target.value as DownloadFilter)}
              title="Show"
              className="bg-slate-800/50 border border-slate-700 rounded-lg py-2 px-3 text-sm text-white focus:outline-none focus:border-cyan-500 transition-colors cursor-pointer"
            >
              <option value="all">All downloads</option>
              <option value="on_disk">On disk</option>
            </select>
            {authors.length > 1 && (
              <select
                value={selectedAuthor}
                onChange={(e) => setSelectedAuthor(e.target.value)}
                className="bg-slate-800/50 border border-slate-700 rounded-lg py-2 px-3 text-sm text-white focus:outline-none focus:border-cyan-500 transition-colors cursor-pointer"
              >
                <option value="">All authors</option>
                {authors.map(a => {
                  const colonIdx = a.lastIndexOf(':');
                  const label = colonIdx > 0 && colonIdx < a.length - 1 ? a.substring(0, colonIdx) : a;
                  return <option key={a} value={a}>{label}</option>;
                })}
              </select>
            )}
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as SortBy)}
              className="bg-slate-800/50 border border-slate-700 rounded-lg py-2 px-3 text-sm text-white focus:outline-none focus:border-cyan-500 transition-colors cursor-pointer"
            >
              <option value="created_at">Date</option>
              <option value="file">Name</option>
              <option value="status">Status</option>
              <option value="progress">Progress</option>
            </select>
            <select
              value={sortOrder}
              onChange={(e) => setSortOrder(e.target.value as SortOrder)}
              className="bg-slate-800/50 border border-slate-700 rounded-lg py-2 px-3 text-sm text-white focus:outline-none focus:border-cyan-500 transition-colors cursor-pointer"
            >
              <option value="desc">Desc</option>
              <option value="asc">Asc</option>
            </select>
          </div>
        </div>

        {/* Error */}
        {/* Downloads List */}
        {loading ? (
          <div className="min-h-[50vh] flex items-center justify-center text-slate-400">
            <div className="text-center">
              <Loader2 className="w-12 h-12 mx-auto mb-4 animate-spin text-cyan-500" />
              <p>Loading downloads...</p>
            </div>
          </div>
        ) : downloads.length === 0 ? (
          <div className="min-h-[50vh] flex items-center justify-center text-slate-400">
            <div className="text-center">
              <Download className="w-12 h-12 mx-auto mb-4 opacity-50" />
              {filter === 'on_disk' ? (
                <>
                  <p>Nothing on disk</p>
                  <p className="text-sm">No finished download's file is still on the server</p>
                </>
              ) : (
                <>
                  <p>No downloads yet</p>
                  <p className="text-sm">Files sent to your Telegram chat will appear here</p>
                </>
              )}
            </div>
          </div>
        ) : (
          <div className="space-y-3">
            {downloads.map((download) => (
              <DownloadItem
                key={download.id}
                download={download}
                onRetry={onRetry}
                onStop={onStop}
                onPause={onPause}
                onResume={onResume}
                onDelete={onDelete}
                showSecured={showSecured}
              />
            ))}
            {loadingMore && (
              <div className="flex justify-center py-4">
                <Loader2 className="w-6 h-6 text-cyan-500 animate-spin" />
              </div>
            )}
          </div>
        )}
      </div>
    </>
  );
}
