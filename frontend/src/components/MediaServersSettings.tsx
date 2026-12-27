import { useState } from 'react';
import { ArrowRight, CheckCircle, Loader2, Plus, RefreshCw, Trash2, X, XCircle } from 'lucide-react';
import {
  useMediaServers, useSaveMediaServer, useDeleteMediaServer, useTestMediaServer, useRefreshMediaServer,
} from '../hooks/useMediaServers';
import type { MediaServer, MediaServerKind, MediaServerOutcome, PathMapping } from '../api/mediaServers';
import { useErrorToast, notify } from '../lib/notify';
import { ConfirmDialog } from './ConfirmDialog';

const INFO: Record<MediaServerKind, { label: string; placeholder: string; keyLabel: string; keyHelp: string }> = {
  jellyfin: {
    label: 'Jellyfin', placeholder: 'http://localhost:8096', keyLabel: 'API key',
    keyHelp: 'Create one in Jellyfin under Dashboard → API Keys.',
  },
  plex: {
    label: 'Plex', placeholder: 'http://localhost:32400', keyLabel: 'Token',
    keyHelp: "The server owner's X-Plex-Token.",
  },
};

const OUTCOME: Record<MediaServerOutcome['status'], { text: string; color: string }> = {
  ok: { text: 'OK', color: 'text-emerald-400' },
  skipped: { text: 'Skipped', color: 'text-slate-300' },
  retrying: { text: 'Will try again', color: 'text-amber-400' },
  error: { text: 'Failed', color: 'text-red-400' },
};

const INPUT = 'w-full min-w-0 bg-slate-700/50 border border-slate-600 rounded-lg py-2 px-3 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-cyan-500 transition-colors';
const BUTTON = 'flex items-center gap-2 px-3 py-2 rounded-lg text-sm text-white transition-colors disabled:opacity-50';

/** Settings → Media servers: tell Jellyfin / Plex when a download lands. */
export function MediaServersSettings() {
  const servers = useMediaServers();
  useErrorToast(servers.error, 'Could not load the media servers');

  return (
    <>
      <p className="text-sm text-slate-400 mb-4">
        When a download finishes, DownLee asks these servers to look at the new files, so the title
        shows up without waiting for their next scheduled scan. Downloads that finish close together
        go out as one refresh, about 30 seconds after the last one.
      </p>
      {servers.isLoading && (
        <div className="flex items-center gap-2 text-slate-400 text-sm"><Loader2 className="w-4 h-4 animate-spin" /> Loading…</div>
      )}
      {servers.isError && !servers.data && <p className="text-sm text-slate-500">Couldn't load the media servers.</p>}
      <div className="space-y-4">
        {servers.data?.map(server => <ServerCard key={server.kind} server={server} />)}
      </div>
    </>
  );
}

const formOf = (s: MediaServer) => ({
  url: s.url, token: '', mappings: s.path_mappings, fallback: s.full_scan_fallback,
});

function ServerCard({ server }: { server: MediaServer }) {
  const info = INFO[server.kind];
  const save = useSaveMediaServer(server.kind);
  const remove = useDeleteMediaServer(server.kind);
  const test = useTestMediaServer(server.kind);
  const refresh = useRefreshMediaServer(server.kind);
  // The form is only taken from the server on mount and after a write, so a
  // poll never overwrites what is being typed.
  const [form, setForm] = useState(() => formOf(server));
  const [confirmRemove, setConfirmRemove] = useState(false);
  useErrorToast(save.error, `Could not save ${info.label}`);
  useErrorToast(remove.error, `Could not remove ${info.label}`);
  useErrorToast(refresh.error, `Could not refresh ${info.label}`);

  const edit = (changes: Partial<typeof form>) => {
    setForm(f => ({ ...f, ...changes }));
    // The result was about what the form said before
    if ('url' in changes || 'token' in changes) test.reset();
  };
  const token = form.token.trim();
  const complete = !!form.url.trim() && (!!token || server.has_token);

  const submit = () => save.mutate({
    url: form.url.trim(), ...(token ? { token } : {}),
    path_mappings: form.mappings, full_scan_fallback: form.fallback,
  }, {
    onSuccess: saved => {
      setForm(formOf(saved));
      notify({ type: 'success', title: `${info.label} saved` });
    },
  });

  const refreshNow = () => refresh.mutate(undefined, {
    onSuccess: ({ last }) => last && notify({
      type: last.status === 'error' ? 'error' : 'success',
      title: last.status === 'error' ? `Could not refresh ${info.label}` : `${info.label} is refreshing`,
      message: last.message,
    }),
  });

  const setMapping = (index: number, changes: Partial<PathMapping>) =>
    edit({ mappings: form.mappings.map((m, i) => (i === index ? { ...m, ...changes } : m)) });

  const result = test.data;
  const id = (field: string) => `${server.kind}-${field}`;

  return (
    <section aria-label={info.label} className="bg-slate-700/30 rounded-lg p-4">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-white font-medium">{info.label}</h3>
        {server.configured && (
          <button
            type="button"
            role="switch"
            aria-checked={server.enabled}
            aria-label={`Refresh ${info.label} when a download finishes`}
            disabled={save.isPending}
            onClick={() => save.mutate({ enabled: !server.enabled })}
            className={`relative w-10 h-6 rounded-full transition-colors shrink-0 ${server.enabled ? 'bg-cyan-600' : 'bg-slate-600'}`}
          >
            <span className={`absolute top-1 left-1 w-4 h-4 rounded-full bg-white transition-transform ${server.enabled ? 'translate-x-4' : ''}`} />
          </button>
        )}
      </div>

      {server.configured && (
        <div className="flex flex-wrap items-center justify-between gap-3 mt-2 mb-4">
          <LastRefresh server={server} />
          <button type="button" onClick={refreshNow} disabled={refresh.isPending} className={`${BUTTON} bg-slate-700 hover:bg-slate-600`}>
            <RefreshCw className={`w-4 h-4 ${refresh.isPending ? 'animate-spin' : ''}`} /> Refresh now
          </button>
        </div>
      )}

      <form className="space-y-3 mt-3" onSubmit={e => { e.preventDefault(); submit(); }}>
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor={id('url')} className="block text-sm text-slate-400 mb-1">Address</label>
            <input id={id('url')} type="text" inputMode="url" autoComplete="off" value={form.url}
              onChange={e => edit({ url: e.target.value })} placeholder={info.placeholder} className={INPUT} />
          </div>
          <div>
            <label htmlFor={id('token')} className="block text-sm text-slate-400 mb-1">{info.keyLabel}</label>
            <input id={id('token')} type="password" autoComplete="new-password" value={form.token}
              onChange={e => edit({ token: e.target.value })}
              placeholder={server.has_token ? 'Saved - leave blank to keep it' : ''} className={INPUT} />
            <p className="text-xs text-slate-500 mt-1">{info.keyHelp}</p>
          </div>
        </div>

        <div>
          <span className="block text-sm text-slate-400">Path mapping</span>
          <p className="text-xs text-slate-500 mb-2">
            Only needed when {info.label} sees the files somewhere else, as in Docker: the folder here, then the same folder there.
          </p>
          {form.mappings.map((m, i) => (
            <div key={i} className="flex items-center gap-2 mb-2">
              <div className="flex-1 min-w-0 flex flex-col sm:flex-row sm:items-center gap-2">
                <input type="text" aria-label={`DownLee folder ${i + 1}`} value={m.from} placeholder="/mnt/media"
                  onChange={e => setMapping(i, { from: e.target.value })} className={INPUT} />
                <ArrowRight className="hidden sm:block w-4 h-4 text-slate-500 shrink-0" />
                <input type="text" aria-label={`${info.label} folder ${i + 1}`} value={m.to} placeholder="/data"
                  onChange={e => setMapping(i, { to: e.target.value })} className={INPUT} />
              </div>
              <button type="button" aria-label={`Remove mapping ${i + 1}`} title="Remove"
                onClick={() => edit({ mappings: form.mappings.filter((_, n) => n !== i) })}
                className="p-2 rounded-lg text-slate-400 hover:text-white hover:bg-slate-700 transition-colors shrink-0">
                <X className="w-4 h-4" />
              </button>
            </div>
          ))}
          <button type="button" onClick={() => edit({ mappings: [...form.mappings, { from: '', to: '' }] })}
            className="flex items-center gap-1 py-1 text-sm text-cyan-400 hover:text-cyan-300 transition-colors">
            <Plus className="w-4 h-4" /> Add a mapping
          </button>
        </div>

        <label className="flex items-start gap-2 text-sm text-slate-300">
          <input type="checkbox" checked={form.fallback} onChange={e => edit({ fallback: e.target.checked })} className="accent-cyan-500 mt-0.5" />
          Scan every library when a download is outside all of them
        </label>

        <div className="flex flex-wrap items-center gap-2">
          <button type="submit" disabled={!complete || save.isPending} className={`${BUTTON} bg-cyan-600 hover:bg-cyan-500`}>
            {save.isPending && <Loader2 className="w-4 h-4 animate-spin" />} Save
          </button>
          <button type="button" disabled={!complete || test.isPending} className={`${BUTTON} bg-slate-700 hover:bg-slate-600`}
            onClick={() => test.mutate({ url: form.url.trim(), ...(token ? { token } : {}) })}>
            {test.isPending && <Loader2 className="w-4 h-4 animate-spin" />} Test connection
          </button>
          {server.configured && (
            <button type="button" onClick={() => setConfirmRemove(true)} disabled={remove.isPending}
              className={`${BUTTON} bg-slate-700 hover:bg-red-600`}>
              <Trash2 className="w-4 h-4" /> Remove
            </button>
          )}
          <div role="status" className="text-sm min-w-0">
            {result?.success && (
              <span className="flex items-center gap-1.5 text-emerald-400">
                <CheckCircle className="w-4 h-4 shrink-0" />
                Connected{result.name ? ` to ${result.name}` : ''}{result.version ? ` (${result.version})` : ''}
              </span>
            )}
            {(test.error || (result && !result.success)) && (
              <span className="flex items-center gap-1.5 text-red-400">
                <XCircle className="w-4 h-4 shrink-0" />
                {test.error ? test.error.message : result && !result.success && result.error}
              </span>
            )}
          </div>
        </div>
        {result?.success && (
          <div className="text-xs text-slate-400">
            {result.libraries.length === 0 ? 'It has no libraries yet.' : 'Its library folders, as it sees them:'}
            <ul className="mt-1 space-y-0.5">
              {result.libraries.map((lib, i) => (
                <li key={i} className="break-all">{lib.name}: <code className="text-cyan-300">{lib.paths.join(', ')}</code></li>
              ))}
            </ul>
          </div>
        )}
      </form>

      <ConfirmDialog
        isOpen={confirmRemove}
        title={`Remove ${info.label}?`}
        message={`Its address and ${info.keyLabel.toLowerCase()} are deleted from DownLee. Nothing changes on the server.`}
        confirmText="Remove"
        variant="danger"
        onConfirm={() => {
          setConfirmRemove(false);
          remove.mutate(undefined, { onSuccess: s => { setForm(formOf(s)); test.reset(); } });
        }}
        onCancel={() => setConfirmRemove(false)}
      />
    </section>
  );
}

function LastRefresh({ server: { last, pending } }: { server: MediaServer }) {
  return (
    <div className="text-xs text-slate-400 min-w-0">
      {last ? (
        <>
          <p>
            Last refresh {new Date(last.at).toLocaleString()} -{' '}
            <span className={OUTCOME[last.status].color}>{OUTCOME[last.status].text}</span>
          </p>
          <p className="break-words">{last.message}</p>
        </>
      ) : <p>Not refreshed yet</p>}
      {pending > 0 && <p className="text-cyan-300">{pending} change{pending === 1 ? '' : 's'} waiting for the next refresh</p>}
    </div>
  );
}
