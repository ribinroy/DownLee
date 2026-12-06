import type { ComponentType } from 'react';
import { Eye, EyeOff, Loader2 } from 'lucide-react';
import { useHiddenSettingsTabs, useSaveHiddenSettingsTabs } from '../hooks/useSettings';
import { toggleHiddenTab } from '../utils/settingsTabs';
import { notify } from '../lib/notify';

export interface VisibilityTab {
  id: string;
  label: string;
  description: string;
  icon: ComponentType<{ className?: string }>;
}

/**
 * Settings -> Visibility: which settings tabs a plain view of the app shows.
 * A hidden tab only appears while the secured view is unlocked (triple-click
 * the header's Live pill, or Ctrl+X) - the same switch that reveals secured
 * sources. The list is saved on the server, so every device hides the same
 * tabs.
 */
export function SettingsVisibility({ tabs }: { tabs: VisibilityTab[] }) {
  const hiddenQuery = useHiddenSettingsTabs();
  const saveMut = useSaveHiddenSettingsTabs();
  const hidden = hiddenQuery.data ?? [];

  const toggle = (id: string) => saveMut.mutate(toggleHiddenTab(hidden, id), {
    onError: e => notify({ type: 'error', title: "Couldn't save", message: (e as Error).message }),
  });

  if (hiddenQuery.isLoading) {
    return <div className="flex items-center gap-2 text-slate-400 text-sm"><Loader2 className="w-4 h-4 animate-spin" /> Loading…</div>;
  }
  if (hiddenQuery.isError) {
    return <p className="text-sm text-slate-400">Couldn't load the visibility settings.</p>;
  }

  const shownCount = tabs.length - tabs.filter(t => hidden.includes(t.id)).length;
  return (
    <div className="space-y-4">
      <p className="text-sm text-slate-400">
        Hidden tabs only appear while the secured view is unlocked - triple-click
        the <span className="text-green-400">Live</span> pill in the header (or press Ctrl+X).
        This tab is always hidden until then. {shownCount} of {tabs.length} shown normally.
      </p>
      <ul className="divide-y divide-slate-700/60 border border-slate-700/60 rounded-lg">
        {tabs.map(tab => {
          const isHidden = hidden.includes(tab.id);
          const Icon = tab.icon;
          return (
            <li key={tab.id} className="flex items-center gap-3 px-3 sm:px-4 py-3">
              <Icon className={`w-4 h-4 shrink-0 ${isHidden ? 'text-slate-600' : 'text-slate-400'}`} />
              <div className="flex-1 min-w-0">
                <div className={`text-sm font-medium ${isHidden ? 'text-slate-500' : 'text-white'}`}>{tab.label}</div>
                <div className="text-xs text-slate-500 truncate">{tab.description}</div>
              </div>
              <span className={`hidden sm:flex items-center gap-1 text-xs ${isHidden ? 'text-amber-400' : 'text-slate-500'}`}>
                {isHidden ? <><EyeOff className="w-3.5 h-3.5" /> Hidden</> : <><Eye className="w-3.5 h-3.5" /> Shown</>}
              </span>
              <button
                type="button"
                role="switch"
                aria-checked={isHidden}
                aria-label={`Hide ${tab.label} unless unlocked`}
                onClick={() => toggle(tab.id)}
                className={`relative w-10 h-6 shrink-0 rounded-full transition-colors ${isHidden ? 'bg-amber-500/80' : 'bg-slate-600'}`}
              >
                <span className={`absolute top-1 left-1 w-4 h-4 rounded-full bg-white transition-transform ${isHidden ? 'translate-x-4' : ''}`} />
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
