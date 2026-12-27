import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Loader2, Pencil } from 'lucide-react';
import type { Download } from '../types';
import { useRenameDownload, useRenameInfo } from '../hooks/useRenameDownload';
import { notify, useErrorToast } from '../lib/notify';

/** "The folder and 2 files named after it are renamed too." */
function alongText(folder: string | null, sidecars: number) {
  const parts = [folder && 'its folder', sidecars > 0 && `${sidecars} file${sidecars === 1 ? '' : 's'} named after it`]
    .filter(Boolean);
  return parts.length ? `Also renames ${parts.join(' and ')}.` : null;
}

/**
 * Rename a finished download: the real file (or folder) on disk, and the row
 * with it. The extension is shown but fixed. Enter saves, Escape cancels.
 */
export function RenameDownloadModal({ download, onClose }: { download: Download; onClose: () => void }) {
  const { data: info, error: refusal } = useRenameInfo(download.id);
  const rename = useRenameDownload();
  const [typed, setTyped] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const name = typed ?? info?.name ?? '';
  const ready = !!info && !!name.trim() && name.trim() !== info.name && !rename.isPending;
  useErrorToast(rename.error, 'Rename failed');

  const loaded = !!info;
  useEffect(() => { if (loaded) inputRef.current?.select(); }, [loaded]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const save = (e: React.FormEvent) => {
    e.preventDefault();
    if (!ready) return;
    rename.mutate({ id: download.id, name: name.trim() }, {
      onSuccess: res => {
        notify(res.renamed
          ? { type: 'success', title: 'Renamed', message: [res.download.file, res.note].filter(Boolean).join(' - ') }
          : { type: 'info', title: 'Name unchanged', message: res.download.file });
        onClose();
      },
    });
  };

  const also = info && alongText(info.folder, info.sidecars.length);
  return createPortal(
    <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-[100] p-4" onClick={onClose}>
      <form
        role="dialog" aria-modal="true" aria-label="Rename download"
        onSubmit={save} onClick={e => e.stopPropagation()}
        className="bg-slate-800 rounded-xl w-full max-w-lg border border-slate-700 shadow-xl"
      >
        <div className="p-4 sm:p-6">
          <h3 className="flex items-center gap-2 text-base sm:text-lg font-semibold text-white mb-3">
            <Pencil className="w-4 h-4 text-cyan-400" />
            Rename {info?.is_dir ? 'folder' : 'file'}
          </h3>
          {refusal ? (
            <p className="text-sm text-slate-300 break-words">{(refusal as Error).message}</p>
          ) : !info ? (
            <div className="flex justify-center py-3"><Loader2 className="w-5 h-5 animate-spin text-slate-400" /></div>
          ) : (
            <>
              <div className="flex items-center rounded-lg border border-slate-600 bg-slate-900/60 focus-within:border-cyan-500">
                {/* 16px on a phone, or iOS zooms the page on focus */}
                <input
                  ref={inputRef} autoFocus value={name} onChange={e => setTyped(e.target.value)}
                  aria-label="New name" enterKeyHint="done" autoComplete="off" spellCheck={false}
                  className="flex-1 min-w-0 bg-transparent px-3 py-2.5 text-base sm:text-sm text-white outline-none"
                />
                {info.ext && <span className="shrink-0 pr-3 text-sm text-slate-500">{info.ext}</span>}
              </div>
              {also && <p className="mt-2 text-xs text-slate-400" title={info.sidecars.join('\n')}>{also}</p>}
            </>
          )}
        </div>
        <div className="flex gap-2 sm:gap-3 p-3 sm:p-4 border-t border-slate-700">
          <button type="button" onClick={onClose} className="flex-1 py-2.5 px-4 bg-slate-700 hover:bg-slate-600 text-white rounded-lg transition-colors">
            {refusal ? 'Close' : 'Cancel'}
          </button>
          {!refusal && (
            <button type="submit" disabled={!ready} className="flex-1 flex items-center justify-center gap-2 py-2.5 px-4 bg-cyan-600 hover:bg-cyan-500 disabled:opacity-50 disabled:hover:bg-cyan-600 text-white rounded-lg transition-colors">
              {rename.isPending && <Loader2 className="w-4 h-4 animate-spin" />}
              Rename
            </button>
          )}
        </div>
      </form>
    </div>,
    document.body,
  );
}
