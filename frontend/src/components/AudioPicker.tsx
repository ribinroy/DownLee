import { AUDIO_FORMATS, AUDIO_QUALITIES, qualityLabel, type AudioFormat, type AudioQuality } from '../utils/audio';

/** MP3 or M4A, and the quality of what gets converted. */
export function AudioPicker({ format, quality, onFormat, onQuality, original = false, disabled = false }: {
  format: AudioFormat;
  quality: AudioQuality;
  onFormat: (format: AudioFormat) => void;
  onQuality: (quality: AudioQuality) => void;
  /** This link's sound goes into the file as it is: there is no quality to pick. */
  original?: boolean;
  disabled?: boolean;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div role="group" aria-label="Audio format" className="flex gap-1.5">
        {AUDIO_FORMATS.map(f => (
          <button
            key={f}
            type="button"
            aria-pressed={format === f}
            disabled={disabled}
            onClick={() => onFormat(f)}
            className={`py-1.5 px-3 rounded-lg text-sm border uppercase transition-colors disabled:opacity-60 ${
              format === f
                ? 'bg-cyan-500/20 border-cyan-500/50 text-white'
                : 'bg-slate-900 border-slate-600 text-slate-300 hover:border-slate-500'
            }`}
          >
            {f}
          </button>
        ))}
      </div>
      {original ? (
        <span className="text-xs text-slate-400">Original sound, not converted</span>
      ) : (
        // 16px on a phone, or iOS zooms the page on focus
        <select
          aria-label="Audio quality"
          value={quality}
          disabled={disabled}
          onChange={e => onQuality(e.target.value as AudioQuality)}
          className="bg-slate-900 border border-slate-600 rounded-lg py-1.5 px-2.5 text-base sm:text-sm text-white focus:outline-none focus:border-cyan-500 disabled:opacity-60"
        >
          {AUDIO_QUALITIES.map(q => <option key={q} value={q}>{qualityLabel(q)}</option>)}
        </select>
      )}
    </div>
  );
}
