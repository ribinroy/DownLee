import { useState } from 'react';
import { Loader2, Music } from 'lucide-react';
import type { Download } from '../types';
import { Tooltip } from './Tooltip';
import { ThemePickerModal } from './ThemePickerModal';
import { ago, themeBadge } from '../utils/folderOptions';

/**
 * The downloads list's ♪: a movie's theme song (movie folders). Green with
 * the song's name when there is one, spinning while it is fetched, muted
 * when there is none yet; a click opens the picker to choose another.
 * Nothing at all for a download that isn't a movie in a folder of its own.
 */
export function ThemeBadge({ download, compact = false }: { download: Download; compact?: boolean }) {
  const [open, setOpen] = useState(false);
  const badge = themeBadge(download);
  if (!badge) return null;
  const theme = download.theme;
  const when = theme?.finished_at ? ` · ${ago(Date.parse(theme.finished_at) / 1000)}` : '';
  const tip = badge.state === 'done' ? `Theme: ${theme?.video?.title || 'theme.mp3'}${when} - click to change`
    : badge.state === 'running' ? 'Fetching the theme song…'
      : badge.state === 'missing' ? 'No theme song found - click to pick one'
        : 'No theme song yet - click to pick one';
  const color = badge.state === 'done' ? 'text-emerald-400 hover:text-emerald-300'
    : badge.state === 'running' ? 'text-cyan-400'
      : badge.state === 'missing' ? 'text-amber-400 hover:text-amber-300' : 'text-slate-500 hover:text-slate-300';
  return (
    <>
      <Tooltip content={tip}>
        <button onClick={() => setOpen(true)} aria-label={tip} className={`flex items-center gap-1 transition-colors min-w-0 ${color}`}>
          {badge.state === 'running' ? <Loader2 className="w-3 h-3 animate-spin shrink-0" /> : <Music className="w-3 h-3 shrink-0" />}
          {!compact && <span className="truncate max-w-[10rem]">{badge.label}</span>}
        </button>
      </Tooltip>
      {open && (
        <ThemePickerModal
          target={{ download_id: download.id }}
          title={download.subfolder || download.file}
          current={theme?.status === 'done' ? theme : null}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}
