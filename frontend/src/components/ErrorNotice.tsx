import { useId, useState } from 'react';
import { Check, ChevronDown, Copy, Loader2 } from 'lucide-react';
import { useErrorAction, type ErrorHandlers } from '../hooks/useErrorAction';
import { copyText } from '../lib/clipboard';
import { notify } from '../lib/notify';
import type { ErrorInfo } from '../types';

/** Past this an error we don't recognise is cut to two lines, the rest under Details. */
const LONG_ERROR = 140;

interface ErrorNoticeProps extends ErrorHandlers {
  /** The original error, as the server sent it. */
  error: string;
  /** What it means - null when the server doesn't know, and then `error` is shown as it is. */
  info?: ErrorInfo | null;
  /** Secured view unlocked: hidden settings tabs may be offered. */
  unlocked: boolean;
  /** From an attempt that is over (it runs again, or was stopped): no advice, just the note. */
  past?: boolean;
}

/** Why a download or a link failed: what happened, what to do, the button that
 *  does it, and the original message under Details. */
export function ErrorNotice({ error, info, unlocked, past = false, ...handlers }: ErrorNoticeProps) {
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const detailsId = useId();
  const resolve = useErrorAction(unlocked);
  const button = past ? null : resolve(info, handlers);
  const hasDetails = !!info || error.length > LONG_ERROR || error.includes('\n');

  const copy = async () => {
    if (await copyText(error)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } else {
      notify({ type: 'error', title: 'Copy failed', message: 'Select the text and copy it by hand.' });
    }
  };

  const heading = info ? (past ? `An earlier attempt failed: ${info.title}` : info.title) : null;
  return (
    <div className="min-w-0 text-sm">
      {heading
        ? <p className={`font-medium break-words ${past ? 'text-slate-400' : 'text-red-300'}`}>{heading}</p>
        : (!open || !hasDetails) && (
          <p className={`break-words ${past ? 'text-slate-400' : 'text-red-400'} ${hasDetails ? 'line-clamp-2' : ''}`}>{error}</p>
        )}
      {info && !past && <p className="mt-0.5 text-slate-300 break-words">{info.hint}</p>}

      {(button || hasDetails) && (
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1">
          {button && (
            <button
              type="button"
              onClick={button.run}
              disabled={button.pending}
              className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-500/20 px-3 py-1.5 text-sm font-medium text-cyan-300 transition-colors hover:bg-cyan-500/30 disabled:opacity-60"
            >
              {button.pending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {button.label}
            </button>
          )}
          {hasDetails && (
            <button
              type="button"
              onClick={() => setOpen(o => !o)}
              aria-expanded={open}
              aria-controls={detailsId}
              className="inline-flex items-center gap-1 py-1.5 text-sm text-slate-400 transition-colors hover:text-slate-200"
            >
              Details
              <ChevronDown className={`h-3.5 w-3.5 transition-transform motion-reduce:transition-none ${open ? 'rotate-180' : ''}`} />
            </button>
          )}
        </div>
      )}

      {hasDetails && open && (
        <div id={detailsId} className="mt-1.5 rounded-lg border border-slate-700 bg-slate-900/70 p-2.5">
          <pre className="max-h-48 select-text overflow-y-auto whitespace-pre-wrap font-mono text-xs text-slate-300 [overflow-wrap:anywhere]">{error}</pre>
          <button
            type="button"
            onClick={copy}
            className="mt-2 inline-flex items-center gap-1.5 rounded-md bg-slate-700/60 px-2.5 py-1.5 text-xs text-slate-200 transition-colors hover:bg-slate-600/70"
          >
            {copied ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
            {copied ? 'Copied' : 'Copy'}
          </button>
        </div>
      )}
    </div>
  );
}
