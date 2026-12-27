import type { AudioFormat, AudioQuality } from '../utils/audio';

export interface FileMeta {
  video?: {
    codec: string;
    width: number;
    height: number;
    bitrate?: number;
    fps?: number;
    bit_depth?: number;
  };
  audio?: {
    codec: string;
    channels?: number;
    sample_rate?: number;
    bitrate?: number;
  };
  duration?: number;
  format?: string;
}

/** An error in plain words (backend/errors.py). Absent for one the server
 *  doesn't recognise: that is shown exactly as it is. */
export interface ErrorInfo {
  code: string;
  title: string;
  hint: string;
  /** What would fix it. `tab` is a settings tab id, for `settings`. */
  action: { kind: 'settings' | 'retry' | 'upgrade_ytdlp' | 'quality'; tab?: string; label: string } | null;
}

export interface Download {
  id: number;
  message_id: string | null;  // UUID for yt-dlp or Telegram message ID as string
  file: string;
  status: 'downloading' | 'waiting' | 'done' | 'failed' | 'stopped' | 'paused';
  progress: number;
  speed: number;
  error: string | null;
  /** What `error` means, when the server knows. */
  error_info?: ErrorInfo | null;
  updated_at: string;
  created_at: string;
  downloaded_bytes: number;
  total_bytes: number;
  pending_time: number | null;
  downloaded_from: string;  // 'telegram' or domain name
  url: string | null;  // Source URL for yt-dlp downloads
  file_deleted: boolean;  // True if physical file was deleted from disk
  author: string | null;  // username:id for telegram, username for downlee
  file_meta: FileMeta | null;  // Video/audio metadata for video files
  /** Files in a VPS folder pull (a multi-file torrent); null for a single file. */
  file_count?: number | null;
  /** Folder of its own a movie was written into (<dest>/<subfolder>/<file>); null = straight in the destination */
  subfolder?: string | null;
  /** The movie's theme song (latest fetch; a done one wins over a later miss) - movie folders */
  theme?: import('../api').ThemeRecord | null;
  thumb_count: number;  // Number of thumbnail images available
  hidden?: boolean;  // Computed: source/watchfolder is secured
  dest_folder?: string | null;  // Computed: configured destination folder
  dest_base?: string | null;  // The folder it was started with, where that isn't its source's
  /** Only the sound was asked for; null/absent = a normal download. */
  audio?: { format: AudioFormat; quality: AudioQuality } | null;
  queue_position?: number | null;  // Place in the download queue while waiting
  /** /api/queue only: why this waiting download is held back by its disk. */
  hold?: DiskHold | null;
  /** "Download later": not before this time (UTC); null = its normal turn. */
  start_at?: string | null;
}

/** A waiting download its disk has no room for (backend/disk_guard.py). */
export interface DiskHold {
  /** `low`: the disk is below its minimum; `size`: this one doesn't fit. */
  kind: 'low' | 'size';
  disk: string;
  message: string;
}

/** Which handler a download belongs to, as the download queue counts them. */
export type QueueSource = 'telegram' | 'ytdlp' | 'vps';

/** GET /api/queue - limits, what is running, and who waits (in start order). */
export interface QueueState {
  /** `global` caps everything; a per-source null means no cap of its own. */
  limits: { global: number } & Record<QueueSource, number | null>;
  max_limit: number;
  active: { total: number } & Record<QueueSource, number>;
  /** Downloads holding a slot right now, oldest first. */
  running: Download[];
  waiting: Download[];
  /** Waiting for a set start time, next first - not in the line yet. */
  scheduled?: Download[];
  /** Stopped + paused downloads - what "resume all" would bring back. */
  resumable: number;
}

export interface StopAllResult extends QueueState {
  stopped: number;
  errors: { message_id: string; file: string; error: string }[];
}

export interface VideoFormat {
  format_id: string;
  ext: string;
  resolution: string;
  height: number | null;
  width?: number;
  filesize: number | null;
  has_audio: boolean;
  tbr?: number;
  label: string;
}

export interface UrlCheckResult {
  supported: boolean;
  error?: string;
  error_info?: ErrorInfo;
  title?: string;
  duration?: number;
  filesize?: number;
  ext?: string;
  uploader?: string;
  formats?: VideoFormat[];
  best_format_id?: string;
  /** The link's sound, for "audio only"; null when it has none. */
  audio?: {
    /** It has AAC, which goes into an M4A as it is. */
    aac: boolean;
    /** There is no picture: a song or a podcast. */
    only: boolean;
    /** Bytes to fetch per format, where known. */
    size: Record<AudioFormat, number | null>;
    /** Where it is saved unless another folder is picked. */
    folder: string;
  } | null;
}

export interface Stats {
  total_downloaded: number;
  total_size: number;
  pending_bytes: number;
  total_speed: number;
  /** Bytes left across running + waiting downloads. */
  remaining_bytes?: number;
  /** Bytes left on running downloads only. */
  running_bytes?: number;
  /** Bytes of downloads waiting their turn in the queue. */
  waiting_bytes?: number;
  running_count?: number;
  waiting_count?: number;
  /** Running/waiting downloads whose size isn't known yet (not in the totals). */
  unsized_count?: number;
  /** Downloads put off to a set time - in none of the figures above. */
  scheduled_bytes?: number;
  scheduled_count?: number;
  scheduled_unsized?: number;
  /** When the next of them starts. */
  next_start_at?: string | null;
  /** Seconds until the whole queue finishes at the current speed; null when nothing is moving. */
  eta_seconds?: number | null;
  downloaded_count: number;
  total_count: number;
  all_count: number;
  active_count: number;
}

export interface DownloadsResponse {
  downloads: Download[];
  has_more: boolean;
  total: number;
}

/** Per-source download specs: destination folder, default quality, hide. */
export interface SourceMapping {
  id: number;
  downloaded_from: string;
  is_secured: boolean;
  folder: string | null;
  quality: string | null;
  created_at: string | null;
  updated_at: string | null;
}

// Analytics types
export interface TimeSeriesPoint {
  label: string;
  count: number;
  size: number;
}

export interface SourceData {
  source: string;
  count: number;
  size: number;
}

export interface AuthorData {
  author: string;
  count: number;
  size: number;
}

export interface HourlyData {
  hour: number;
  count: number;
}

export interface AnalyticsSummary {
  total_downloads: number;
  total_size: number;
  completed: number;
  failed: number;
  success_rate: number;
}

export interface AnalyticsData {
  time_series: TimeSeriesPoint[];
  by_source: SourceData[];
  by_author: AuthorData[];
  by_status: Record<string, number>;
  hourly_distribution: HourlyData[];
  summary: AnalyticsSummary;
  period_days: number;
  group_by: 'day' | 'hour';
}
