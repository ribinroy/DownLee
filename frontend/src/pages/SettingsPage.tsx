import { useState, useEffect, useRef } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { Loader2, CheckCircle, Key, Globe, Cookie, Wrench, Server, Send, TerminalSquare, Users, Wand2, Gauge, Glasses, EyeOff, Clapperboard, HardDrive, Tv, Timer, Activity, Music, ChevronDown } from 'lucide-react';
import type { SyncThumbnailsResult } from '../api';
import {
  useCookies, useSaveCookies, useSyncThumbnails,
  useJobSchedules, useCheckFiles, useThemeSync, useHiddenSettingsTabs,
} from '../hooks/useSettings';
import { SettingsVisibility } from '../components/SettingsVisibility';
import { groupTabs, isSettingsTabVisible, VISIBILITY_TAB } from '../utils/settingsTabs';
import { JobSchedule, JobOption } from '../components/JobSchedule';
import { useUpdatePassword } from '../hooks/useMisc';
import { VpsSettings } from '../components/VpsSettings';
import { SourcesSettings } from '../components/SourcesSettings';
import { TelegramSettings } from '../components/TelegramSettings';
import { QueriesSettings } from '../components/QueriesSettings';
import { UsersSettings } from '../components/UsersSettings';
import { useLayoutContext } from '../components/Layout';
import { settingsTab } from '../routes';
import { RenameRulesSettings } from '../components/RenameRulesSettings';
import { SessionsSettings } from '../components/SessionsSettings';
import { SpeedTestSettings } from '../components/SpeedTestSettings';
import { SpeedLimitSettings } from '../components/SpeedLimitSettings';
import { VrSettings } from '../components/VrSettings';
import { MediaServersSettings } from '../components/MediaServersSettings';
import { FolderSettings } from '../components/FolderSettings';
import { AudioSettings } from '../components/AudioSettings';
import { DuplicateFinder } from '../components/DuplicateFinder';
import { YtdlpUpdateCard } from '../components/YtdlpUpdateCard';
import { StatusSettings } from '../components/StatusSettings';
import { LowDiskSettings } from '../components/LowDiskSettings';
import { clearToken } from '../api';
import { formatBytes } from '../utils/format';
import { useErrorToast, useSuccessToast, notify } from '../lib/notify';

type TabType = 'password' | 'sources' | 'folders' | 'audio' | 'renaming' | 'cookies' | 'jobs' | 'vps' | 'telegram' | 'queries' | 'users' | 'network' | 'vr' | 'storage' | 'media-servers' | 'speed' | 'status' | typeof VISIBILITY_TAB;
const TAB_IDS: TabType[] = ['password', 'status', 'sources', 'folders', 'audio', 'renaming', 'cookies', 'telegram', 'queries', 'users', 'vps', 'vr', 'media-servers', 'jobs', 'network', 'speed', 'storage', VISIBILITY_TAB];

export function SettingsPage() {
  const { refreshDownloads, showSecured } = useLayoutContext();
  const hiddenTabsQuery = useHiddenSettingsTabs();
  const hiddenTabs = hiddenTabsQuery.data;
  const { tab } = useParams<{ tab?: string }>();
  const navigate = useNavigate();
  const isValidTab = (t?: string): t is TabType => !!t && (TAB_IDS as string[]).includes(t);
  const [activeTab, setActiveTab] = useState<TabType>(isValidTab(tab) ? tab : 'password');

  // Keep the active tab in sync with the URL (/settings/:tab)
  useEffect(() => {
    if (isValidTab(tab)) setActiveTab(tab);
    else if (!tab) setActiveTab('password');
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab]);

  // Sidebar groups opened by hand; the one with the active tab is always open
  const [openGroups, setOpenGroups] = useState<string[]>([]);

  // Navigate to a tab's unique URL (also updates activeTab via the effect)
  const goToTab = (id: TabType) => navigate(settingsTab(id));

  // Mutations / queries
  const passwordMut = useUpdatePassword();
  const cookiesQuery = useCookies(activeTab === 'cookies');
  const saveCookiesMut = useSaveCookies();
  const syncMut = useSyncThumbnails();
  const schedulesQuery = useJobSchedules(activeTab === 'jobs');

  // Password state
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [passwordError, setPasswordError] = useState<string | null>(null);
  useErrorToast(passwordError, "Couldn't change the password");
  const [passwordSuccess, setPasswordSuccess] = useState(false);
  useSuccessToast(passwordSuccess, 'Password updated');
  const passwordLoading = passwordMut.isPending;

  // Cookies state (editable; seeded from the query)
  const [cookiesContent, setCookiesContent] = useState('');
  const [cookiesError, setCookiesError] = useState<string | null>(null);
  useErrorToast(cookiesError, "Couldn't save the cookies");
  const [cookiesSuccess, setCookiesSuccess] = useState(false);
  useSuccessToast(cookiesSuccess, 'Cookies saved');
  const cookiesLoading = cookiesQuery.isLoading;
  const cookiesSaving = saveCookiesMut.isPending;

  // Jobs state
  const [syncResult, setSyncResult] = useState<SyncThumbnailsResult | null>(null);
  const [syncError, setSyncError] = useState<string | null>(null);
  useErrorToast(syncError, 'Thumbnail sync failed');
  const syncRunning = syncMut.isPending;
  const themeSyncMut = useThemeSync();
  useErrorToast(themeSyncMut.error, 'Theme sync failed');
  const handleThemeSync = () => themeSyncMut.mutate(undefined, {
    onSuccess: r => notify({
      type: 'success',
      title: 'Themes synced',
      message: [
        `${r.folders} folder${r.folders === 1 ? '' : 's'}`,
        r.themes_removed ? `${r.themes_removed} themes of deleted movies removed` : '',
        r.moved ? `${r.moved} movies moved` : '',
        r.themes_queued ? `${r.themes_queued} themes queued` : '',
      ].filter(Boolean).join(' · ') + (r.themes_removed || r.moved || r.themes_queued ? '' : ' · nothing to do'),
    }),
  });
  const checkFilesMut = useCheckFiles();
  const handleCheckFiles = () => checkFilesMut.mutate(undefined, {
    onSuccess: r => {
      const changes = [
        r.marked_missing ? `${r.marked_missing} marked missing` : '',
        r.restored ? `${r.restored} found again` : '',
      ].filter(Boolean).join(', ');
      notify({
        type: 'success',
        title: 'Files checked',
        message: `${r.present} of ${r.checked} on disk · ${changes || 'no changes'}`,
      });
    },
    onError: e => notify({ type: 'error', title: 'File check failed', message: e.message }),
  });

  // Seed the editable cookies textarea when the query resolves.
  useEffect(() => {
    if (cookiesQuery.data !== undefined) setCookiesContent(cookiesQuery.data);
  }, [cookiesQuery.data]);

  const handleSaveCookies = async () => {
    setCookiesError(null);
    setCookiesSuccess(false);
    try {
      const result = await saveCookiesMut.mutateAsync(cookiesContent);
      if (result.error) {
        setCookiesError(result.error);
      } else {
        setCookiesSuccess(true);
        setTimeout(() => setCookiesSuccess(false), 3000);
      }
    } catch {
      setCookiesError('Failed to save cookies');
    }
  };

  const handleSyncThumbnails = async () => {
    setSyncError(null);
    setSyncResult(null);
    try {
      setSyncResult(await syncMut.mutateAsync());
    } catch {
      setSyncError('Failed to run thumbnail sync');
    }
  };

  const handlePasswordSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setPasswordError(null);
    setPasswordSuccess(false);

    if (newPassword !== confirmPassword) {
      setPasswordError('New passwords do not match');
      return;
    }

    if (newPassword.length < 8) {
      setPasswordError('Password must be at least 8 characters');
      return;
    }

    try {
      await passwordMut.mutateAsync({ currentPassword, newPassword });
      setPasswordSuccess(true);
      setCurrentPassword('');
      setNewPassword('');
      setConfirmPassword('');
    } catch (err) {
      setPasswordError(err instanceof Error ? err.message : 'Failed to update password');
    }
  };

  const tabs: { id: TabType; label: string; description: string; icon: typeof Key; show: boolean }[] = [
    { id: 'password', label: 'Password', description: 'Change your account password', icon: Key, show: true },
    { id: 'status', label: 'Status', description: 'Is everything working?', icon: Activity, show: true },
    { id: 'sources', label: 'Sources', description: 'Per-source folders & defaults', icon: Globe, show: true },
    { id: 'folders', label: 'Movies & themes', description: 'Movie folders & theme songs', icon: Clapperboard, show: true },
    { id: 'audio', label: 'Audio', description: 'Music folder, format & quality', icon: Music, show: true },
    { id: 'renaming', label: 'Renaming', description: 'Rewrite filenames before download', icon: Wand2, show: true },
    { id: 'cookies', label: 'Cookies', description: 'yt-dlp browser cookies', icon: Cookie, show: true },
    { id: 'telegram', label: 'Telegram', description: 'Account login & monitored channels', icon: Send, show: true },
    { id: 'queries', label: 'Queries', description: 'Bot chat commands', icon: TerminalSquare, show: true },
    { id: 'users', label: 'Users', description: 'Roles & bot access', icon: Users, show: true },
    { id: 'vps', label: 'VPS Connection', description: 'Remote SSH/SFTP server', icon: Server, show: true },
    { id: 'vr', label: 'VR headset', description: 'HereSphere & DeoVR library feed', icon: Glasses, show: true },
    { id: 'media-servers', label: 'Media servers', description: 'Refresh Jellyfin & Plex', icon: Tv, show: true },
    { id: 'jobs', label: 'Jobs', description: 'Maintenance & tools', icon: Wrench, show: true },
    { id: 'network', label: 'Network', description: 'Speed test to this device', icon: Gauge, show: true },
    { id: 'speed', label: 'Speed limits', description: 'Download speed & schedule', icon: Timer, show: true },
    { id: 'storage', label: 'Storage', description: 'Free space & duplicate files', icon: HardDrive, show: true },
    { id: VISIBILITY_TAB, label: 'Visibility', description: 'Tabs hidden until unlocked', icon: EyeOff, show: true },
  ];
  // Locked and the hidden list not in yet: show no tab at all rather than
  // flash the hidden ones for a moment.
  const hiddenPending = !showSecured && hiddenTabs === undefined && hiddenTabsQuery.isPending;
  const groups = groupTabs(hiddenPending ? [] : tabs.filter(t => t.show && isSettingsTabVisible(t.id, hiddenTabs ?? [], showSecured)));
  const visibleTabs = groups.flatMap(g => g.tabs);
  const activeGroup = groups.find(g => g.tabs.some(t => t.id === activeTab));
  const activeTabMeta = visibleTabs.find(t => t.id === activeTab) ?? visibleTabs[0];
  const activeVisible = visibleTabs.some(t => t.id === activeTab);
  const shownTab = activeVisible ? activeTab : null;

  // A hidden tab's URL (a bookmark, or locking while on it) falls back to the
  // first tab still shown.
  useEffect(() => {
    if (hiddenPending || activeVisible || !visibleTabs.length) return;
    navigate(settingsTab(visibleTabs[0].id), { replace: true });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hiddenPending, activeVisible, visibleTabs[0]?.id]);

  // The strips scroll sideways on a phone: bring the group and the tab in use
  // into view. scrollLeft rather than scrollIntoView, which could move the page.
  const navRef = useRef<HTMLElement | null>(null);
  const activeGroupId = activeGroup?.id;
  useEffect(() => {
    navRef.current?.querySelectorAll('[aria-current], [aria-pressed="true"]').forEach(button => {
      const strip = button.parentElement!;
      const box = strip.getBoundingClientRect();
      const b = button.getBoundingClientRect();
      if (b.left < box.left) strip.scrollLeft -= box.left - b.left;
      else if (b.right > box.right) strip.scrollLeft += b.right - box.right;
    });
  }, [activeTab, activeGroupId]);

  return (
    <div className="max-w-7xl mx-auto px-3 sm:px-4 py-4 sm:py-6 w-full">
      <div className="flex flex-col md:flex-row md:items-start gap-4 sm:gap-6">
        {/* Title and tabs, pinned rather than scrolled away with the content:
            the VPS and Jobs panels are several screens tall, and having to
            scroll back to the top to reach another section is miserable.
            Together they are never taller than the window (7rem = the header
            and the page's padding), so the tabs scroll inside it.
            `self-start` matters - a stretched flex item is its own scroll
            container's full height and sticky would never engage. On phones
            the wrapper is no box at all (`contents`): the title scrolls away
            and the tabs are two horizontal strips under the header. */}
        <div className="contents md:flex md:flex-col md:gap-4 md:w-64 md:shrink-0 md:self-start
                        md:sticky md:top-20 md:z-20 md:max-h-[calc(100dvh-7rem)]">
        <div className="md:shrink-0">
          <h1 className="text-xl sm:text-2xl font-bold text-white">Settings</h1>
          <p className="text-slate-400 text-xs sm:text-sm">Manage your preferences and configuration</p>
        </div>
        <nav ref={navRef} className="sticky top-14 md:static z-20 md:min-h-0
                        flex flex-col gap-1
                        -mx-3 px-3 py-2 sm:-mx-4 sm:px-4 md:mx-0 md:p-2
                        md:overflow-y-auto
                        border-b md:border border-slate-700/70 md:rounded-xl
                        bg-slate-900/85 md:bg-slate-800/40 backdrop-blur-xl">
          {/* On a phone the groups are a strip of their own, the open one's tabs below it */}
          <div className="flex md:hidden gap-1 overflow-x-auto">
            {groups.map(g => (
              <button
                key={g.id}
                onClick={() => { if (g !== activeGroup) goToTab(g.tabs[0].id); }}
                aria-pressed={g === activeGroup}
                className={`shrink-0 px-3 py-2 rounded-lg text-xs font-semibold transition-colors ${
                  g === activeGroup ? 'bg-slate-700 text-white' : 'text-slate-400 hover:text-white'
                }`}
              >
                {g.label}
              </button>
            ))}
          </div>
          {groups.map(g => {
            const here = g === activeGroup;
            const open = here || openGroups.includes(g.id);
            return (
              <div key={g.id} className={here ? '' : 'hidden md:block'}>
                <button
                  onClick={() => { if (!here) setOpenGroups(ids => (open ? ids.filter(id => id !== g.id) : [...ids, g.id])); }}
                  aria-expanded={open}
                  aria-disabled={here || undefined}
                  aria-controls={`settings-group-${g.id}`}
                  className={`hidden md:flex w-full items-center justify-between px-4 py-2 rounded-lg text-xs font-semibold uppercase tracking-wide transition-colors ${
                    here ? 'text-slate-300 cursor-default' : 'text-slate-500 hover:text-white hover:bg-slate-700/40'
                  }`}
                >
                  {g.label}
                  {!here && <ChevronDown className={`w-4 h-4 transition-transform motion-reduce:transition-none ${open ? '' : '-rotate-90'}`} />}
                </button>
                <div
                  id={`settings-group-${g.id}`}
                  className={`flex gap-1 overflow-x-auto md:flex-col md:overflow-x-visible ${open ? '' : 'md:hidden'}`}
                >
                  {g.tabs.map(tab => {
                    const Icon = tab.icon;
                    const active = activeTab === tab.id;
                    return (
                      <button
                        key={tab.id}
                        onClick={() => goToTab(tab.id)}
                        title={tab.description}
                        aria-current={active ? 'page' : undefined}
                        className={`group flex shrink-0 items-center gap-3 px-3 sm:px-4 py-2.5 rounded-lg text-left transition-colors whitespace-nowrap md:whitespace-normal ${
                          active
                            ? 'bg-cyan-500/15 text-cyan-400 md:border md:border-cyan-500/30'
                            : 'text-slate-400 hover:text-white hover:bg-slate-700/40 md:border md:border-transparent'
                        }`}
                      >
                        <Icon className={`w-4 h-4 shrink-0 ${active ? '' : 'text-slate-500 group-hover:text-slate-300'}`} />
                        <span className="flex flex-col min-w-0">
                          <span className="text-sm font-medium">{tab.label}</span>
                          <span className={`hidden md:block text-xs truncate ${active ? 'text-cyan-400/70' : 'text-slate-500'}`}>
                            {tab.description}
                          </span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </nav>
        </div>

        {/* Content */}
        <div className="flex-1 min-w-0 bg-slate-800/50 border border-slate-700 rounded-xl p-4 sm:p-6">
          {shownTab && activeTabMeta && shownTab !== 'vps' && (
            <div className="hidden md:flex items-center gap-2 mb-5 pb-4 border-b border-slate-700/60">
              <activeTabMeta.icon className="w-5 h-5 text-cyan-400" />
              <div>
                <h2 className="text-base font-semibold text-white leading-tight">{activeTabMeta.label}</h2>
                <p className="text-xs text-slate-400">{activeTabMeta.description}</p>
              </div>
            </div>
          )}
        {!shownTab && (
          hiddenPending
            ? <div className="flex items-center gap-2 text-slate-400 text-sm"><Loader2 className="w-4 h-4 animate-spin" /> Loading…</div>
            : !visibleTabs.length && <p className="text-sm text-slate-400">No settings to show.</p>
        )}
        {shownTab === 'password' && (
          <>
            <form onSubmit={handlePasswordSubmit} className="space-y-3">
              <div>
                <label className="block text-sm text-slate-400 mb-1">Current Password</label>
                <input
                  type="password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  className="w-full bg-slate-700/50 border border-slate-600 rounded-lg py-2 px-3 text-white placeholder-slate-400 focus:outline-none focus:border-cyan-500 transition-colors"
                  required
                />
              </div>

              <div>
                <label className="block text-sm text-slate-400 mb-1">New Password</label>
                <input
                  type="password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  className="w-full bg-slate-700/50 border border-slate-600 rounded-lg py-2 px-3 text-white placeholder-slate-400 focus:outline-none focus:border-cyan-500 transition-colors"
                  required
                />
              </div>

              <div>
                <label className="block text-sm text-slate-400 mb-1">Confirm New Password</label>
                <input
                  type="password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  className="w-full bg-slate-700/50 border border-slate-600 rounded-lg py-2 px-3 text-white placeholder-slate-400 focus:outline-none focus:border-cyan-500 transition-colors"
                  required
                />
              </div>

              <button
                type="submit"
                disabled={passwordLoading}
                className="w-full bg-cyan-600 hover:bg-cyan-700 text-white font-medium py-2 rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2 mt-4"
              >
                {passwordLoading ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" />
                    Updating...
                  </>
                ) : (
                  'Update Password'
                )}
              </button>
            </form>

            <SessionsSettings onSignedOut={() => { clearToken(); window.location.reload(); }} />
          </>
        )}

        {shownTab === 'status' && <StatusSettings tabs={visibleTabs} />}

        {shownTab === 'sources' && <SourcesSettings onChange={refreshDownloads} />}

        {shownTab === 'folders' && <FolderSettings />}
        {shownTab === 'renaming' && <RenameRulesSettings />}

        {shownTab === 'cookies' && (
          <>
            <div className="text-sm text-slate-400 mb-4 space-y-2">
              <p>
                Paste your browser cookies here for sites with Cloudflare protection.
                Use a browser extension like "Get cookies.txt LOCALLY" to export cookies.
              </p>
              <p className="text-amber-400/80">
                <strong>Important:</strong> For CDN-protected sites, you need cookies from both the main site AND the CDN domain.
                Visit the video page in your browser to trigger Cloudflare on the CDN, then export all cookies.
              </p>
            </div>

            {cookiesLoading ? (
              <div className="flex items-center justify-center py-8">
                <Loader2 className="w-6 h-6 text-cyan-500 animate-spin" />
              </div>
            ) : (
              <>
                <textarea
                  value={cookiesContent}
                  onChange={(e) => setCookiesContent(e.target.value)}
                  placeholder="# Netscape HTTP Cookie File&#10;# Paste cookies here...&#10;.example.com&#9;TRUE&#9;/&#9;FALSE&#9;0&#9;session_id&#9;abc123"
                  className="w-full h-64 bg-slate-700/50 border border-slate-600 rounded-lg py-2 px-3 text-white placeholder-slate-500 focus:outline-none focus:border-cyan-500 transition-colors font-mono text-xs resize-none"
                />
                <button
                  onClick={handleSaveCookies}
                  disabled={cookiesSaving}
                  className="w-full bg-cyan-600 hover:bg-cyan-700 text-white font-medium py-2 rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2 mt-4"
                >
                  {cookiesSaving ? (
                    <>
                      <Loader2 className="w-4 h-4 animate-spin" />
                      Saving...
                    </>
                  ) : (
                    'Save Cookies'
                  )}
                </button>
              </>
            )}
          </>
        )}

        {shownTab === 'telegram' && <TelegramSettings />}

        {shownTab === 'queries' && <QueriesSettings />}

        {shownTab === 'users' && <UsersSettings />}

        {shownTab === 'vps' && <VpsSettings onChange={refreshDownloads} />}

        {shownTab === 'network' && <SpeedTestSettings />}
        {shownTab === 'speed' && <SpeedLimitSettings />}
        {shownTab === 'storage' && (
          <div className="space-y-8">
            <LowDiskSettings />
            <DuplicateFinder />
          </div>
        )}

        {shownTab === 'audio' && <AudioSettings />}

        {shownTab === 'vr' && <VrSettings />}

        {shownTab === 'media-servers' && <MediaServersSettings />}

        {shownTab === VISIBILITY_TAB && (
          <SettingsVisibility tabs={tabs.filter(t => t.id !== VISIBILITY_TAB)} />
        )}

        {shownTab === 'jobs' && (
          <>
            <p className="text-sm text-slate-400 mb-4">
              Maintenance jobs and tools.
            </p>

            <YtdlpUpdateCard
              schedule={schedulesQuery.data?.schedules.ytdlp_upgrade}
              tz={schedulesQuery.data?.tz ?? null}
            />

            {/* Sync Thumbnails */}
            <div className="bg-slate-700/30 rounded-lg p-4 mb-4">
              <div className="flex items-center justify-between mb-2">
                <div>
                  <h3 className="text-white font-medium text-sm">Sync Thumbnails</h3>
                  <p className="text-xs text-slate-400 mt-0.5">
                    Generate missing thumbnails, clean up orphans, fix DB counts, and clear the player's seek previews.
                  </p>
                </div>
              </div>

              <JobOption
                jobId="sync_thumbnails"
                option="after_download"
                schedule={schedulesQuery.data?.schedules.sync_thumbnails}
                label="Take screenshots after each download"
                hint="Off: finished videos get no screenshots until this job runs - schedule it below."
              />

              <button
                onClick={handleSyncThumbnails}
                disabled={syncRunning}
                className="w-full bg-cyan-600 hover:bg-cyan-700 text-white font-medium py-2 rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2 mt-3"
              >
                {syncRunning ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" />
                    Running...
                  </>
                ) : (
                  'Run Sync'
                )}
              </button>

              {syncResult && (
                <div className="mt-3 bg-slate-800/50 rounded-lg p-3 space-y-1.5">
                  <div className="flex items-center gap-2 text-green-400 text-sm font-medium mb-2">
                    <CheckCircle className="w-4 h-4" />
                    Sync complete
                  </div>
                  <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs">
                    {syncResult.generated > 0 && (
                      <div className="text-green-400">Generated: {syncResult.generated}</div>
                    )}
                    {syncResult.skipped > 0 && (
                      <div className="text-slate-400">Already had thumbs: {syncResult.skipped}</div>
                    )}
                    {syncResult.orphan_deleted > 0 && (
                      <div className="text-amber-400">Orphans deleted: {syncResult.orphan_deleted}</div>
                    )}
                    {syncResult.db_count_fixed > 0 && (
                      <div className="text-cyan-400">DB counts fixed: {syncResult.db_count_fixed}</div>
                    )}
                    {syncResult.meta_extracted > 0 && (
                      <div className="text-cyan-400">Meta extracted: {syncResult.meta_extracted}</div>
                    )}
                    {syncResult.failed > 0 && (
                      <div className="text-red-400">Failed: {syncResult.failed}</div>
                    )}
                    {syncResult.no_duration > 0 && (
                      <div className="text-slate-500">No duration: {syncResult.no_duration}</div>
                    )}
                    {syncResult.not_video > 0 && (
                      <div className="text-slate-500">Not video: {syncResult.not_video}</div>
                    )}
                    {syncResult.explorer_pruned > 0 && (
                      <div className="text-amber-400">
                        Explorer thumbs pruned: {syncResult.explorer_pruned}
                        {syncResult.explorer_freed > 0 && ` (${formatBytes(syncResult.explorer_freed)})`}
                      </div>
                    )}
                    {(syncResult.explorer_migrated ?? 0) > 0 && (
                      <div className="text-slate-400">Explorer thumbs carried over: {syncResult.explorer_migrated}</div>
                    )}
                    {(syncResult.seek_previews_deleted ?? 0) > 0 && (
                      <div className="text-amber-400">
                        Seek previews cleared: {syncResult.seek_previews_deleted}
                        {` (${formatBytes(syncResult.seek_previews_freed ?? 0)})`}
                      </div>
                    )}
                    {syncResult.generated === 0 && !syncResult.seek_previews_deleted && syncResult.orphan_deleted === 0 && syncResult.db_count_fixed === 0 && syncResult.meta_extracted === 0 && syncResult.failed === 0 && syncResult.explorer_pruned === 0 && (
                      <div className="col-span-2 text-slate-400">Everything is already in sync.</div>
                    )}
                  </div>
                </div>
              )}

              <JobSchedule
                jobId="sync_thumbnails"
                schedule={schedulesQuery.data?.schedules.sync_thumbnails}
                tz={schedulesQuery.data?.tz ?? null}
              />
            </div>

            {/* Check files on disk */}
            <div className="bg-slate-700/30 rounded-lg p-4">
              <div>
                <h3 className="text-white font-medium text-sm">Check Files on Disk</h3>
                <p className="text-xs text-slate-400 mt-0.5">
                  Look for every finished download's file and mark it present or deleted to match.
                </p>
              </div>

              <button
                onClick={handleCheckFiles}
                disabled={checkFilesMut.isPending}
                className="w-full bg-cyan-600 hover:bg-cyan-700 text-white font-medium py-2 rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2 mt-3"
              >
                {checkFilesMut.isPending ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" />
                    Checking...
                  </>
                ) : (
                  'Run Check'
                )}
              </button>

              <JobSchedule
                jobId="check_files"
                schedule={schedulesQuery.data?.schedules.check_files}
                tz={schedulesQuery.data?.tz ?? null}
              />
            </div>

            {/* Movie themes */}
            <div className="bg-slate-700/30 rounded-lg p-4">
              <div>
                <h3 className="text-white font-medium text-sm">Sync Movie Themes</h3>
                <p className="text-xs text-slate-400 mt-0.5">
                  In every movie folder library: delete theme.mp3 where the movie was deleted (and the
                  folder, once empty), then fetch the missing themes.
                </p>
              </div>
              <button
                onClick={handleThemeSync}
                disabled={themeSyncMut.isPending}
                className="w-full bg-cyan-600 hover:bg-cyan-700 text-white font-medium py-2 rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2 mt-3"
              >
                {themeSyncMut.isPending ? (<><Loader2 className="w-4 h-4 animate-spin" />Syncing...</>) : 'Run Theme Sync'}
              </button>
              <JobSchedule
                jobId="theme_sync"
                schedule={schedulesQuery.data?.schedules.theme_sync}
                tz={schedulesQuery.data?.tz ?? null}
              />
            </div>
          </>
        )}
        </div>
      </div>
    </div>
  );
}
