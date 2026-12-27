import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Plus, HardDrive, Magnet, AlertCircle } from 'lucide-react';
import { ROUTES } from '../routes';
import { AddUrlModal } from './AddUrlModal';
import { onAddUrl } from '../lib/addUrl';
import { DownloadQueueButton } from './DownloadQueue';

export const isTorrentFile = (f: File) =>
  /\.torrent$/i.test(f.name) || f.type === 'application/x-bittorrent';

/** An element that takes file drops itself (the explorer's upload area) marks
 *  itself with this attribute; drops and drags over it are left to it. */
export const OWN_DROP_ATTR = 'data-own-drop';

const inOwnDropZone = (target: EventTarget | null) =>
  target instanceof Element && !!target.closest(`[${OWN_DROP_ATTR}]`);

const isTyping = (target: EventTarget | null) => {
  const el = target as HTMLElement | null;
  if (!el || !el.tagName) return false;
  return el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable;
};

/**
 * Starting a download from anywhere in the app: the floating + (and the queue
 * and VPS buttons stacked above it), Ctrl+V of a link outside an input, and a
 * .torrent dropped anywhere. Mounted once by Layout, so every page has it.
 */
export function GlobalAdd({ showSecured, vpsReady, onStop }: {
  showSecured: boolean;
  vpsReady: boolean;
  onStop: (messageId: string) => Promise<void>;
}) {
  const navigate = useNavigate();
  const location = useLocation();

  const [open, setOpen] = useState(false);
  const [pastedUrl, setPastedUrl] = useState<string | null>(null);
  const [droppedTorrents, setDroppedTorrents] = useState<File[] | null>(null);
  const [dragState, setDragState] = useState<'active' | 'reject' | null>(null);
  // dragenter/dragleave fire for every child element the pointer crosses, so
  // leaving the window is told by a depth counter rather than the last event.
  const dragDepth = useRef(0);
  const dragStateRef = useRef<'active' | 'reject' | null>(null);
  const rejectTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Paste a link outside an input -> the add dialog, preloaded with it. A page
  // that uses Ctrl+V itself (the explorer's file clipboard) cancels the
  // keydown, which means no paste event reaches here.
  useEffect(() => {
    const handlePaste = (e: ClipboardEvent) => {
      if (open || e.defaultPrevented) return;
      if (isTyping(e.target) || isTyping(document.activeElement)) return;
      const text = e.clipboardData?.getData('text')?.trim();
      if (!text) return;
      e.preventDefault();
      setDroppedTorrents(null);
      setPastedUrl(text);
      setOpen(true);
      if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
    };
    document.addEventListener('paste', handlePaste);
    return () => document.removeEventListener('paste', handlePaste);
  }, [open]);

  // A link handed over by another part of the app (lib/addUrl)
  useEffect(() => onAddUrl(url => {
    setDroppedTorrents(null);
    setPastedUrl(url);
    setOpen(true);
  }), []);

  // Drop a .torrent anywhere -> the add dialog, preloaded with it. The
  // listeners are window-wide and swallow every file drop outside an own drop
  // zone: the browser's default is to navigate away and open the file.
  useEffect(() => {
    const hasFiles = (e: DragEvent) =>
      Array.from(e.dataTransfer?.types ?? []).includes('Files');

    const flash = (state: 'active' | 'reject' | null, ms = 0) => {
      if (rejectTimer.current) clearTimeout(rejectTimer.current);
      dragStateRef.current = state;
      setDragState(state);
      if (ms) rejectTimer.current = setTimeout(() => flash(null), ms);
    };
    // Over an own drop zone the overlay steps aside, so it can't claim a drop
    // that is really an upload.
    const track = (e: DragEvent) => {
      const want = inOwnDropZone(e.target) ? null : 'active';
      if (dragStateRef.current !== want) flash(want);
    };

    const onEnter = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      dragDepth.current += 1;
      if (!inOwnDropZone(e.target)) e.preventDefault();
      track(e);
    };
    const onOver = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      track(e);
      if (inOwnDropZone(e.target)) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
    };
    const onLeave = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      dragDepth.current = Math.max(0, dragDepth.current - 1);
      if (dragDepth.current === 0) flash(null);
    };
    const onDrop = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      dragDepth.current = 0;
      if (inOwnDropZone(e.target)) { flash(null); return; }
      e.preventDefault();
      // Take every .torrent in the drop, not just the first: dropping a folder
      // of them is the whole point of dragging more than one.
      const torrents = Array.from(e.dataTransfer?.files ?? []).filter(isTorrentFile);
      if (!torrents.length) {
        // Only .torrent files mean anything here - say so instead of
        // silently dropping it on the floor.
        flash('reject', 2500);
        return;
      }
      flash(null);
      setDroppedTorrents(torrents);
      setPastedUrl(null);
      setOpen(true);
    };

    window.addEventListener('dragenter', onEnter);
    window.addEventListener('dragover', onOver);
    window.addEventListener('dragleave', onLeave);
    window.addEventListener('drop', onDrop);
    return () => {
      window.removeEventListener('dragenter', onEnter);
      window.removeEventListener('dragover', onOver);
      window.removeEventListener('dragleave', onLeave);
      window.removeEventListener('drop', onDrop);
      if (rejectTimer.current) clearTimeout(rejectTimer.current);
    };
  }, []);

  // The VPS shortcut is pointless on the VPS page itself.
  const showVps = vpsReady && !location.pathname.startsWith(ROUTES.VPS);

  return (
    <>
      {showVps && (
        <div className="group fixed bottom-20 right-4 sm:bottom-24 sm:right-6 z-40">
          <button
            onClick={() => navigate(ROUTES.VPS)}
            aria-label="VPS files"
            className="p-3 sm:p-4 bg-gradient-to-br from-violet-500 to-purple-600 hover:from-violet-400 hover:to-purple-500 text-white rounded-full shadow-lg shadow-purple-500/25 transition-all hover:scale-105"
          >
            <HardDrive className="w-5 h-5 sm:w-6 sm:h-6" />
          </button>
          <div className="absolute bottom-full left-1/2 -translate-x-1/2 mb-2 px-2 py-1 bg-slate-900 text-white text-xs rounded opacity-0 group-hover:opacity-100 transition-opacity whitespace-nowrap pointer-events-none z-50">
            VPS files
          </div>
        </div>
      )}

      {/* Queue button - running/total, opens the queue modal. Sits above the
          VPS button when that one is shown. */}
      <DownloadQueueButton
        showSecured={showSecured}
        onStop={onStop}
        className={showVps ? 'bottom-36 sm:bottom-[10.5rem]' : 'bottom-20 sm:bottom-24'}
      />

      <div className="group fixed bottom-4 right-4 sm:bottom-6 sm:right-6 z-40">
        <button
          onClick={() => setOpen(true)}
          aria-label="Add URL download"
          className="p-3 sm:p-4 bg-gradient-to-br from-cyan-500 to-blue-600 hover:from-cyan-400 hover:to-blue-500 text-white rounded-full shadow-lg shadow-cyan-500/25 transition-all hover:scale-105"
        >
          <Plus className="w-5 h-5 sm:w-6 sm:h-6" />
        </button>
        <div className="absolute bottom-full left-1/2 -translate-x-1/2 mb-2 px-2 py-1 bg-slate-900 text-white text-xs rounded opacity-0 group-hover:opacity-100 transition-opacity whitespace-nowrap pointer-events-none z-50">
          Add URL download
        </div>
      </div>

      <AddUrlModal
        isOpen={open}
        onClose={() => { setOpen(false); setPastedUrl(null); setDroppedTorrents(null); }}
        initialUrl={pastedUrl}
        initialFiles={droppedTorrents}
        showSecured={showSecured}
      />

      {/* Drag-and-drop overlay - above the modal, so a torrent can be dropped
          onto it as well as onto the page behind it. */}
      {dragState && (
        <div className="fixed inset-0 z-[120] flex items-center justify-center bg-slate-950/70 backdrop-blur-sm pointer-events-none p-6">
          <div className={`flex flex-col items-center gap-3 px-8 py-10 rounded-2xl border-2 border-dashed text-center ${
            dragState === 'reject'
              ? 'border-red-400/60 bg-red-500/10'
              : 'border-purple-400/60 bg-purple-500/10'
          }`}>
            {dragState === 'reject' ? (
              <>
                <AlertCircle className="w-10 h-10 text-red-400" />
                <p className="text-base font-medium text-red-300">No .torrent files in that drop</p>
                <p className="text-sm text-slate-400">Drop one or more .torrent files to send them to a VPS torrent client.</p>
              </>
            ) : (
              <>
                <Magnet className="w-10 h-10 text-purple-300" />
                <p className="text-base font-medium text-white">Drop .torrent files</p>
                <p className="text-sm text-slate-400">Drop as many as you like — they open in the add dialog and are sent one after another.</p>
              </>
            )}
          </div>
        </div>
      )}
    </>
  );
}
