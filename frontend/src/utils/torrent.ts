import type { TorrentClient } from '../api';

/** Every torrent client DownLee can drive, in display order, with what each
 *  one can do - so a screen loops over this instead of naming clients, and
 *  hides a control the client doesn't have rather than letting it 400. */
export interface TorrentClientInfo {
  id: TorrentClient;
  label: string;
  /** Has a download queue to jump (rTorrent has none). */
  forceStart: boolean;
  /** Can rename a torrent / its files over its API. */
  rename: boolean;
  /** Downloads into a separate temp folder first. */
  tempDir: boolean;
  urlLabel: string;
  urlPlaceholder: string;
  urlHelp: string;
}

export const TORRENT_CLIENTS: readonly TorrentClientInfo[] = [
  {
    id: 'transmission', label: 'Transmission', forceStart: true, rename: true, tempDir: true,
    urlLabel: 'Web/RPC URL',
    urlPlaceholder: 'e.g., https://your-box.seedhost.eu/user/transmission/web/',
    urlHelp: 'The Transmission web UI URL works — it is normalized to the RPC endpoint on save.',
  },
  {
    id: 'qbittorrent', label: 'qBittorrent', forceStart: true, rename: true, tempDir: true,
    urlLabel: 'WebUI URL',
    urlPlaceholder: 'e.g., https://your-box.seedhost.eu/qbittorrent/',
    urlHelp: 'The base qBittorrent WebUI URL.',
  },
  {
    id: 'rtorrent', label: 'rTorrent', forceStart: false, rename: false, tempDir: false,
    urlLabel: 'XML-RPC URL',
    urlPlaceholder: 'e.g., https://your-box.seedhost.eu/user/rutorrent/',
    urlHelp: 'An /RPC2 endpoint, or the ruTorrent URL - pointed at its plugins/rpc/rpc.php on save. Same login as ruTorrent.',
  },
];

export function torrentClientInfo(id: TorrentClient): TorrentClientInfo {
  return TORRENT_CLIENTS.find(c => c.id === id) ?? TORRENT_CLIENTS[0];
}

/** The top folder every file sits in, if they all share one - the torrent's
 *  own folder. Not the torrent's name: a client can rename the torrent while
 *  the folder on disk keeps its original name. */
export function commonRoot(paths: string[]): string | null {
  if (!paths.length || !paths.every(p => p.includes('/'))) return null;
  const first = paths[0].slice(0, paths[0].indexOf('/'));
  return paths.every(p => p.startsWith(`${first}/`)) ? first : null;
}
