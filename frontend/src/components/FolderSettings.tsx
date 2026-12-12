import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Clapperboard, FolderOpen, FolderPlus, Loader2, Music, RefreshCw } from 'lucide-react';
import type { DestinationFolder, FolderOptions, OrganizePlan } from '../api';
import { useFolderOptions, useSaveFolderOptions, usePreviewOrganizeFolder, useSyncThemes } from '../hooks/useSettings';
import { useLayoutContext } from './Layout';
import { useErrorToast, notify } from '../lib/notify';
import { ConfirmDialog } from './ConfirmDialog';
import { organizeSummary } from '../utils/folderOptions';
import { FolderActivity } from './FolderActivity';
import { FolderBrowser } from './FolderBrowser';
import { browseLocal } from '../api';

/**
 * Settings → Folders: per destination folder, whether a movie gets a folder
 * of its own (`ABC.mp4` → `ABC/ABC.mp4`), its theme song as `theme.mp3`,
 * and whether the files already there are organised the same way.
 */
export function FolderSettings() {
  // Two views, the choice in the URL (?view=activity) so a reload or a
  // shared link lands on the same one
  const [params, setParams] = useSearchParams();
  const view = params.get('view') === 'activity' ? 'activity' : 'folders';
  const setView = (v: 'folders' | 'activity') => setParams(p => {
    const next = new URLSearchParams(p);
    if (v === 'activity') next.set('view', 'activity'); else next.delete('view');
    return next;
  }, { replace: true });

  return (
    <>
      <div role="tablist" aria-label="Folders" className="flex gap-1 mb-4 border-b border-slate-700">
        {(['folders', 'activity'] as const).map(v => (
          <button
            key={v}
            role="tab"
            aria-selected={view === v}
            onClick={() => setView(v)}
            className={`px-3 py-2 text-sm -mb-px border-b-2 transition-colors ${view === v
              ? 'border-cyan-500 text-white' : 'border-transparent text-slate-400 hover:text-slate-200'}`}
          >
            {v === 'folders' ? 'Folders' : 'Activity'}
          </button>
        ))}
      </div>
      {view === 'folders' ? <FolderOptionsList /> : <FolderActivity />}
    </>
  );
}

function FolderOptionsList() {
  const { showSecured } = useLayoutContext();
  const folders = useFolderOptions(showSecured);
  const save = useSaveFolderOptions();
  const preview = usePreviewOrganizeFolder();
  const [pending, setPending] = useState<{ path: string; plan: OrganizePlan } | null>(null);
  useErrorToast(folders.error, 'Could not load the folders');
  useErrorToast(save.error, 'Could not save');
  useErrorToast(preview.error, 'Could not look through the folder');

  const set = (path: string, changes: Partial<FolderOptions>) =>
    save.mutate({ path, changes }, {
      onSuccess: res => {
        if (res.organizing) notify({ type: 'info', title: 'Organising the folder', message: path });
      },
    });

  // Existing files are moved on disk - show what would happen first.
  const askIncludeExisting = (path: string) =>
    preview.mutate(path, { onSuccess: plan => setPending({ path, plan }) });

  const list = folders.data?.folders ?? [];

  // Any folder on the server, not only the ones a source writes to: picked,
  // it starts with movie folders on (a folder with every option off isn't kept)
  const [browsing, setBrowsing] = useState(false);
  const addFolder = (path: string) => save.mutate({ path, changes: { movie_folders: true } }, {
    onSuccess: () => notify({ type: 'success', title: 'Folder added', message: path }),
  });

  // Sync themes: fetch the missing ones of the movies already there - moves nothing.
  const sync = useSyncThemes();
  useErrorToast(sync.error, 'Could not sync the themes');
  const syncThemes = (path: string) => sync.mutate(path, {
    onSuccess: res => notify({
      type: 'info',
      title: res.started ? `Fetching ${res.started} theme${res.started === 1 ? '' : 's'}` : 'Every movie has its theme',
      message: res.started ? 'Follow them under Activity' : path,
    }),
  });

  return (
    <>
      <p className="text-sm text-slate-400 mb-4">
        Turn a download folder into a movie library. A video downloaded into it gets a folder of
        its own - <code className="text-cyan-300">ABC.mp4</code> lands at{' '}
        <code className="text-cyan-300">ABC/ABC.mp4</code> - and, with the theme song on, yt-dlp
        finds the movie's theme on YouTube and keeps it beside it as{' '}
        <code className="text-cyan-300">theme.mp3</code> (what Plex and Jellyfin play as theme
        music). A download that already is a folder keeps it; episodes stay as they are.
      </p>

      {folders.isLoading && (
        <div className="flex items-center gap-2 text-slate-400 text-sm"><Loader2 className="w-4 h-4 animate-spin" /> Loading…</div>
      )}
      {!folders.isLoading && list.length === 0 && (
        <p className="text-sm text-slate-500">No destination folders yet - set one under Sources, VPS or a torrent client.</p>
      )}

      <div className="flex justify-end mb-3">
        <button
          type="button"
          onClick={() => setBrowsing(true)}
          className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs bg-slate-700 text-slate-200 hover:bg-slate-600"
        >
          <FolderPlus className="w-4 h-4" /> Add a folder
        </button>
      </div>
      <FolderBrowser
        isOpen={browsing}
        onClose={() => setBrowsing(false)}
        onConfirm={paths => { setBrowsing(false); if (paths[0]) addFolder(paths[0]); }}
        browseFn={browseLocal}
        singleSelect
        title="Add a movie folder"
        alreadyAdded={list.map(f => f.path)}
      />

      <div className="space-y-3">
        {list.map(folder => (
          <FolderCard
            key={folder.path}
            folder={folder}
            busy={preview.isPending && preview.variables === folder.path}
            onChange={changes => set(folder.path, changes)}
            onIncludeExisting={() => askIncludeExisting(folder.path)}
            syncing={sync.isPending && sync.variables === folder.path}
            onSyncThemes={() => syncThemes(folder.path)}
          />
        ))}
      </div>

      <ConfirmDialog
        isOpen={!!pending}
        title="Organise the files already there?"
        message={pending ? organizeSummary(pending.plan) : ''}
        confirmText={pending && pending.plan.moved.length + pending.plan.themes.length > 0 ? 'Organise' : 'Turn on'}
        variant="warning"
        onConfirm={() => { if (pending) set(pending.path, { include_existing: true }); setPending(null); }}
        onCancel={() => setPending(null)}
      />
    </>
  );
}

function FolderCard({ folder, busy, onChange, onIncludeExisting, syncing, onSyncThemes }: {
  folder: DestinationFolder;
  busy: boolean;
  onChange: (changes: Partial<FolderOptions>) => void;
  onIncludeExisting: () => void;
  syncing?: boolean;
  onSyncThemes?: () => void;
}) {
  const o = folder.options;
  return (
    <div className="bg-slate-700/30 rounded-lg p-4">
      <div className="flex items-start gap-2 mb-3 min-w-0">
        <FolderOpen className="w-4 h-4 text-cyan-400 mt-0.5 shrink-0" />
        <div className="min-w-0">
          <div className="text-sm text-white font-medium break-all">{folder.path}</div>
          <div className="text-xs text-slate-500">
            {folder.sources.length ? folder.sources.join(', ') : 'Added by hand'}
            {!folder.exists && ' · folder not found'}
          </div>
        </div>
        {o.theme_song && folder.exists && onSyncThemes && (
          <button
            type="button"
            onClick={onSyncThemes}
            disabled={syncing}
            className="ml-auto flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs bg-cyan-500/15 text-cyan-300 hover:bg-cyan-500/25 disabled:opacity-50 shrink-0"
            title="Fetch the theme of every movie here that has none - nothing is moved"
          >
            <RefreshCw className={`w-3 h-3 ${syncing ? 'animate-spin' : ''}`} />
            Sync themes
          </button>
        )}
      </div>
      <div className="space-y-2">
        <Switch
          icon={<Clapperboard className="w-4 h-4" />}
          label="A folder of its own per movie"
          hint="ABC.mp4 → ABC/ABC.mp4"
          checked={o.movie_folders}
          onChange={v => onChange({ movie_folders: v })}
        />
        <Switch
          icon={<Music className="w-4 h-4" />}
          label="Theme song"
          hint="theme.mp3 in the movie's folder, found with yt-dlp"
          checked={o.theme_song}
          disabled={!o.movie_folders}
          onChange={v => onChange({ theme_song: v })}
        />
        <Switch
          icon={busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <FolderOpen className="w-4 h-4" />}
          label="Also the files already there"
          hint="Moves existing movies into folders of their own, each time a download here starts or ends"
          checked={o.include_existing}
          disabled={!o.movie_folders || busy}
          onChange={v => (v ? onIncludeExisting() : onChange({ include_existing: false }))}
        />
      </div>
    </div>
  );
}

function Switch({ icon, label, hint, checked, disabled, onChange }: {
  icon: React.ReactNode;
  label: string;
  hint: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (value: boolean) => void;
}) {
  return (
    <label className={`flex items-center gap-3 ${disabled ? 'opacity-50' : 'cursor-pointer'}`}>
      <span className="text-slate-400 shrink-0">{icon}</span>
      <span className="flex-1 min-w-0">
        <span className="block text-sm text-slate-200">{label}</span>
        <span className="block text-xs text-slate-500">{hint}</span>
      </span>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className={`relative w-10 h-6 rounded-full transition-colors shrink-0 ${checked ? 'bg-cyan-600' : 'bg-slate-600'}`}
      >
        <span className={`absolute top-1 left-1 w-4 h-4 rounded-full bg-white transition-transform ${checked ? 'translate-x-4' : ''}`} />
      </button>
    </label>
  );
}
