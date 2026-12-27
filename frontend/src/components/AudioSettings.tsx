import { useState } from 'react';
import { AlertCircle, Folder, Loader2, RotateCcw } from 'lucide-react';
import { browseLocal } from '../api';
import type { AudioSettingsChanges } from '../api/audio';
import { useAudioSettings, useSaveAudioSettings } from '../hooks/useAudioSettings';
import { notify, useErrorToast } from '../lib/notify';
import { AudioPicker } from './AudioPicker';
import { FolderBrowser } from './FolderBrowser';

/**
 * Settings -> Audio: where the sound of a link is saved when "Audio" is picked
 * in the add dialog, and as what. Every control saves on change.
 */
export function AudioSettings() {
  const query = useAudioSettings();
  const saveMut = useSaveAudioSettings();
  const [browsing, setBrowsing] = useState(false);
  useErrorToast(query.error, "Couldn't load the audio settings");

  const save = (changes: AudioSettingsChanges) => saveMut.mutate(changes, {
    onError: e => notify({ type: 'error', title: "Couldn't save", message: e.message }),
  });

  const data = query.data;
  if (!data) {
    return query.isError
      ? <p className="text-sm text-slate-400">Couldn't load the audio settings.</p>
      : <div className="flex items-center gap-2 text-slate-400 text-sm"><Loader2 className="w-4 h-4 animate-spin" /> Loading…</div>;
  }

  return (
    <div className="space-y-5">
      <p className="text-sm text-slate-400">
        When you add a link you can save only its sound, with the cover and tags. A single download can
        still go to another folder or format.
      </p>

      <section aria-labelledby="audio-folder" className="rounded-lg border border-slate-700/60 bg-slate-900/40 p-3 space-y-3">
        <div>
          <h3 id="audio-folder" className="text-sm font-medium text-white">Music folder</h3>
          <p className="text-xs text-slate-500">
            For the audio of every source. A hidden source keeps its own folder.
          </p>
        </div>
        <p className="flex items-start gap-2 text-sm text-slate-200 min-w-0">
          <Folder className="w-4 h-4 mt-0.5 text-cyan-400 shrink-0" />
          <span className="break-all">{data.folder}</span>
        </p>
        {data.problem && (
          <p role="alert" className="flex items-start gap-2 text-xs text-red-400">
            <AlertCircle className="w-4 h-4 shrink-0" /> <span className="break-words min-w-0">{data.problem}</span>
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => setBrowsing(true)}
            disabled={saveMut.isPending}
            className="rounded-lg bg-cyan-600 hover:bg-cyan-500 disabled:opacity-50 px-3 py-2 text-sm text-white transition-colors"
          >
            Choose folder
          </button>
          {!data.is_default && (
            <button
              type="button"
              onClick={() => save({ folder: null })}
              disabled={saveMut.isPending}
              title={data.default_folder}
              className="flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm text-slate-300 hover:text-white hover:bg-slate-700/60 disabled:opacity-50"
            >
              <RotateCcw className="w-4 h-4" /> Use default
            </button>
          )}
        </div>
      </section>

      <section aria-labelledby="audio-format" className="rounded-lg border border-slate-700/60 bg-slate-900/40 p-3 space-y-3">
        <h3 id="audio-format" className="text-sm font-medium text-white">Format and quality</h3>
        <AudioPicker
          format={data.format}
          quality={data.quality}
          disabled={saveMut.isPending}
          onFormat={format => save({ format })}
          onQuality={quality => save({ quality })}
        />
        <p className="text-xs text-slate-500">
          {data.format === 'm4a'
            ? 'Sound that is already AAC goes in as it is; the quality is for the rest.'
            : 'Plays everywhere. The sound is converted, so M4A is closer to the original where a site has AAC.'}
        </p>
      </section>

      {browsing && (
        <FolderBrowser
          isOpen
          onClose={() => setBrowsing(false)}
          onConfirm={paths => { setBrowsing(false); if (paths[0]) save({ folder: paths[0] }); }}
          browseFn={browseLocal}
          singleSelect
          title="Music folder"
          initialPath={data.is_default ? null : data.folder}
        />
      )}
    </div>
  );
}
