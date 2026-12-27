import { useState } from 'react';
import { ArrowDown, ArrowUp, CalendarClock, Gauge, Loader2, Plus, Timer, Trash2 } from 'lucide-react';
import type { SpeedLimits, SpeedRule } from '../api/speedLimits';
import { useSaveSpeedLimits, useSpeedLimits } from '../hooks/useSpeedLimits';
import { useStats } from '../hooks/useDownloads';
import { useErrorToast } from '../lib/notify';
import { formatSpeed } from '../utils/format';
import {
  WEEKDAYS, describeDays, describeReason, describeWhen, describeWindow, formatLimit, moveRule,
  parseMBps, serverTime, toMBps,
} from '../utils/speedLimits';

const DEFAULT_LIMIT = 5 * 1024 * 1024;
const MAX_RULES = 20;
const FIELD = 'bg-slate-800 border border-slate-600 rounded-lg py-1.5 px-2 text-sm text-white focus:outline-none focus:border-cyan-500';
const CHECKBOX = 'w-4 h-4 rounded border-slate-500 bg-slate-800 text-cyan-500 focus:ring-cyan-500 cursor-pointer';
const ICON_BUTTON = 'p-2 rounded-lg text-slate-400 hover:text-white hover:bg-slate-600/50 transition-colors disabled:opacity-30 disabled:pointer-events-none';

/** An MB/s number, saved on Enter or when it loses focus - not per key
 *  press, or typing "20" would hold every download to 2 for a moment. */
function LimitField({ value, label, bounds, onSave }: {
  value: number; label: string; bounds: Pick<SpeedLimits, 'min_limit' | 'max_limit'>; onSave: (limit: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const commit = () => {
    if (draft === null) return;
    if (draft === toMBps(value)) { setDraft(null); setError(null); return; }
    const parsed = parseMBps(draft, bounds.min_limit, bounds.max_limit);
    if ('error' in parsed) { setError(parsed.error); return; }
    setDraft(null);
    setError(null);
    if (parsed.limit !== value) onSave(parsed.limit);
  };
  return (
    <span className="inline-flex items-center gap-1.5 flex-wrap">
      <input
        type="text"
        inputMode="decimal"
        aria-label={label}
        aria-invalid={!!error}
        value={draft ?? toMBps(value)}
        onChange={e => { setDraft(e.target.value); setError(null); }}
        onBlur={commit}
        onKeyDown={e => {
          if (e.key === 'Enter') commit();
          if (e.key === 'Escape') { setDraft(null); setError(null); }
        }}
        className={`${FIELD} w-20 text-right ${error ? 'border-red-500' : ''}`}
      />
      <span className="text-sm text-slate-400">MB/s</span>
      {error && <span className="text-xs text-red-400">{error}</span>}
    </span>
  );
}

/** A time of day, saved when it loses focus: the browser reports every
 *  half-typed time on the way to the one meant. */
function TimeField({ value, label, onSave }: { value: string; label: string; onSave: (time: string) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <input
      type="time"
      aria-label={label}
      value={draft ?? value}
      onChange={e => setDraft(e.target.value)}
      onBlur={() => {
        if (draft && draft !== value) onSave(draft);
        setDraft(null);
      }}
      className={`${FIELD} cursor-pointer`}
    />
  );
}

function RuleRow({ rule, index, count, active, bounds, onChange, onMove, onDelete }: {
  rule: SpeedRule; index: number; count: number; active: boolean;
  bounds: Pick<SpeedLimits, 'min_limit' | 'max_limit'>;
  onChange: (patch: Partial<SpeedRule>) => void; onMove: (by: -1 | 1) => void; onDelete: () => void;
}) {
  const name = `Rule ${index + 1}`;
  const toggleDay = (day: number) => {
    const days = rule.days.includes(day) ? rule.days.filter(d => d !== day) : [...rule.days, day].sort((a, b) => a - b);
    if (days.length) onChange({ days });  // the server refuses a rule with no day
  };
  return (
    <li aria-label={name} className={`rounded-lg border p-3 ${active ? 'border-cyan-500/50 bg-cyan-500/5' : 'border-slate-600/50 bg-slate-800/40'}`}>
      <div className="flex items-center gap-2">
        <label className="flex items-center gap-2 cursor-pointer select-none min-w-0">
          <input type="checkbox" checked={rule.enabled} onChange={e => onChange({ enabled: e.target.checked })} className={CHECKBOX} />
          <span className="text-sm text-white font-medium">{name}</span>
        </label>
        {active && <span className="text-[11px] px-1.5 py-0.5 rounded bg-cyan-500/20 text-cyan-300">In force</span>}
        {!rule.enabled && <span className="text-[11px] text-slate-500">Off</span>}
        <div className="ml-auto flex items-center">
          <button onClick={() => onMove(-1)} disabled={index === 0} aria-label={`Move ${name} up`} title="Move up" className={ICON_BUTTON}><ArrowUp className="w-4 h-4" /></button>
          <button onClick={() => onMove(1)} disabled={index === count - 1} aria-label={`Move ${name} down`} title="Move down" className={ICON_BUTTON}><ArrowDown className="w-4 h-4" /></button>
          <button onClick={onDelete} aria-label={`Delete ${name}`} title="Delete" className={`${ICON_BUTTON} hover:text-red-400`}><Trash2 className="w-4 h-4" /></button>
        </div>
      </div>

      <div className={`mt-3 space-y-3 ${rule.enabled ? '' : 'opacity-60'}`}>
        <div className="flex items-center gap-x-4 gap-y-3 flex-wrap">
          <span className="inline-flex items-center gap-2 text-sm text-slate-400">
            <TimeField value={rule.start} label={`${name} start`} onSave={start => onChange({ start })} />
            to
            <TimeField value={rule.end} label={`${name} end`} onSave={end => onChange({ end })} />
          </span>
          <span className="inline-flex items-center gap-2 flex-wrap">
            <select
              aria-label={`${name} speed`}
              value={rule.limit === null ? 'full' : 'limit'}
              onChange={e => onChange({ limit: e.target.value === 'full' ? null : DEFAULT_LIMIT })}
              className={`${FIELD} cursor-pointer`}
            >
              <option value="limit">Limit to</option>
              <option value="full">Unlimited</option>
            </select>
            {rule.limit !== null && (
              <LimitField value={rule.limit} label={`${name} limit in MB/s`} bounds={bounds} onSave={limit => onChange({ limit })} />
            )}
          </span>
        </div>
        <div className="flex items-center gap-1 sm:gap-1.5 flex-wrap">
          {WEEKDAYS.map(day => (
            <button
              key={day.value}
              onClick={() => toggleDay(day.value)}
              title={day.label}
              aria-label={`${name} ${day.label}`}
              aria-pressed={rule.days.includes(day.value)}
              className={`w-8 h-8 rounded-full text-[11px] font-medium transition-colors ${
                rule.days.includes(day.value)
                  ? 'bg-cyan-500/25 text-cyan-300 border border-cyan-500/50'
                  : 'bg-slate-800 text-slate-500 border border-slate-700 hover:text-slate-300'
              }`}
            >
              {day.short}
            </button>
          ))}
        </div>
        <p className="text-[11px] text-slate-500">{describeWindow(rule)} · {describeDays(rule.days)}</p>
      </div>
    </li>
  );
}

/**
 * Settings → Speed limits: one ceiling for all local downloads together, and
 * time windows that override it. Every control saves on change and running
 * downloads follow at once.
 */
export function SpeedLimitSettings() {
  const { data, isLoading, error } = useSpeedLimits();
  const { save, editRules, isPending } = useSaveSpeedLimits();
  const { data: stats } = useStats();
  useErrorToast(error, "Couldn't load the speed limits");

  if (!data) {
    return isLoading
      ? <div className="flex justify-center py-8"><Loader2 className="w-6 h-6 animate-spin text-slate-500" /></div>
      : <p className="text-sm text-slate-400">Couldn't load the speed limits.</p>;
  }

  const addRule = () => editRules(rules => [...rules, {
    // Off until it says what it should: every edit applies at once
    id: `r${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`,
    enabled: false, start: '08:00', end: '18:00', days: [0, 1, 2, 3, 4, 5, 6], limit: data.limit ?? DEFAULT_LIMIT,
  }]);

  return (
    <>
      <p className="text-sm text-slate-400 mb-4">
        One limit for everything DownLee downloads to this server - Telegram, URLs and VPS transfers
        together, however many run at once. Torrents download on the VPS and are not affected.
      </p>

      <section aria-label="In force now" className="bg-slate-700/30 rounded-lg p-4 mb-4">
        <h3 className="text-white font-medium text-sm flex items-center gap-2">
          <Gauge className="w-4 h-4 text-cyan-400" /> In force now
          {isPending && <Loader2 className="w-3.5 h-3.5 animate-spin text-slate-500" />}
        </h3>
        <p className="text-2xl font-semibold text-white mt-2">{formatLimit(data.current.limit)}</p>
        <p className="text-sm text-slate-400 mt-1">{describeReason(data)}</p>
        <p className="text-sm text-slate-400">
          {data.next
            ? <>Changes to <span className="text-slate-200">{formatLimit(data.next.limit)}</span> {describeWhen(data.next.at, data.now)}</>
            : 'No change scheduled'}
        </p>
        <p className="text-xs text-slate-500 mt-2">
          Server time {serverTime(data.now)}{data.tz ? ` ${data.tz}` : ''}
          {!!stats?.total_speed && <> · downloading at {formatSpeed(stats.total_speed)}</>}
        </p>
      </section>

      <section aria-label="Overall limit" className="bg-slate-700/30 rounded-lg p-4 mb-4">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <label className="flex items-center gap-2 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={data.limit !== null}
              onChange={e => save({ limit: e.target.checked ? DEFAULT_LIMIT : null })}
              className={CHECKBOX}
            />
            <span className="text-white font-medium text-sm flex items-center gap-2">
              <Timer className="w-4 h-4 text-cyan-400" /> Limit the overall speed
            </span>
          </label>
          {data.limit !== null && (
            <LimitField value={data.limit} label="Overall limit in MB/s" bounds={data} onSave={limit => save({ limit })} />
          )}
        </div>
        <p className="text-xs text-slate-500 mt-2">Applies whenever no rule below does.</p>
      </section>

      <section aria-label="Schedule" className="bg-slate-700/30 rounded-lg p-4">
        <div className="flex items-center justify-between gap-3">
          <h3 className="text-white font-medium text-sm flex items-center gap-2">
            <CalendarClock className="w-4 h-4 text-cyan-400" /> Schedule
          </h3>
          <button
            onClick={addRule}
            disabled={data.rules.length >= MAX_RULES}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-sm transition-colors disabled:opacity-50"
          >
            <Plus className="w-4 h-4" /> Add a rule
          </button>
        </div>
        <p className="text-xs text-slate-500 mt-2">
          When rules overlap, the one higher in the list wins. Times are the server's
          {data.tz ? ` (${data.tz})` : ''}; a window past midnight belongs to the day it starts on.
        </p>
        {data.rules.length > 0 ? (
          <ol className="mt-3 space-y-3">
            {data.rules.map((rule, index) => (
              <RuleRow
                key={rule.id}
                rule={rule}
                index={index}
                count={data.rules.length}
                active={rule.id === data.current.rule_id}
                bounds={data}
                onChange={patch => editRules(rules => rules.map(r => (r.id === rule.id ? { ...r, ...patch } : r)))}
                onMove={by => editRules(rules => moveRule(rules, index, by))}
                onDelete={() => editRules(rules => rules.filter(r => r.id !== rule.id))}
              />
            ))}
          </ol>
        ) : (
          <p className="text-sm text-slate-400 mt-3">No rules yet - for example 2 MB/s by day and unlimited at night.</p>
        )}
      </section>

      <p className="text-xs text-slate-500 mt-4">
        Changes reach running downloads within a second. Live streams that yt-dlp records through
        ffmpeg, and pages that only download through the browser fallback, can't be slowed down.
      </p>
    </>
  );
}
