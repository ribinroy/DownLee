import { io, Socket } from 'socket.io-client';
import type { Download, ErrorInfo, Stats } from '../types';
import type { DiskHoldEvent } from './diskGuard';

const API_BASE = import.meta.env.DEV ? (import.meta.env.VITE_API_BASE || 'http://localhost:4444') : window.location.origin;

let socket: Socket | null = null;

export interface ProgressUpdate {
  message_id: string;  // String to avoid JS precision loss
  progress: number;
  downloaded_bytes: number;
  total_bytes: number;
  speed: number;
  pending_time: number | null;
}

export interface StatusUpdate {
  message_id: string;  // String to avoid JS precision loss
  status: Download['status'];
  error?: string;
  error_info?: ErrorInfo;
}

export interface DeletedUpdate {
  message_id: string;  // String to avoid JS precision loss
}

export interface ThemeUpdate {
  message_id: string;
  theme: import('./index').ThemeRecord;
}

/** A download's file was renamed. `bulk`: a whole library folder was - refetch. */
export interface RenamedUpdate extends Partial<Pick<Download, 'id' | 'file' | 'subfolder' | 'file_deleted' | 'theme'>> {
  message_id?: string | null;
  bulk?: boolean;
  count?: number;
}

export interface FileCountUpdate {
  message_id: string;
  file_count: number;
}

export interface MetaUpdate {
  message_id: string;
  file_meta: Download['file_meta'];
}

export interface SocketHandlers {
  onProgress: (data: ProgressUpdate) => void;
  onStatus: (data: StatusUpdate) => void;
  onNew: (data: Download) => void;
  onDeleted: (data: DeletedUpdate) => void;
  onMeta: (data: MetaUpdate) => void;
  /** A VPS folder pull counted its files. */
  onFileCount?: (data: FileCountUpdate) => void;
  /** A movie's theme song started, finished or failed (movie folders). */
  onTheme?: (data: ThemeUpdate) => void;
  /** A download was renamed, from the list, the explorer or the rename rules. */
  onRenamed?: (data: RenamedUpdate) => void;
  onStats: (data: Stats) => void;
  /** The download queue changed (limits, order, or who is waiting). */
  onQueueChanged?: () => void;
  /** A disk went into or out of hold (low-disk protection). */
  onDiskHold?: (data: DiskHoldEvent) => void;
  onConnect: () => void;
  onDisconnect: () => void;
}

export function connectSocket(handlers: SocketHandlers): Socket {
  if (socket?.connected) {
    return socket;
  }

  socket = io(API_BASE, {
    transports: ['websocket', 'polling'],
    reconnection: true,
    reconnectionAttempts: 10,
    reconnectionDelay: 1000,
  });

  socket.on('connect', () => {
    console.log('WebSocket connected');
    handlers.onConnect();
  });

  socket.on('disconnect', () => {
    console.log('WebSocket disconnected');
    handlers.onDisconnect();
  });

  // Listen for specific events
  socket.on('download:progress', handlers.onProgress);
  socket.on('download:status', handlers.onStatus);
  socket.on('download:new', handlers.onNew);
  socket.on('download:deleted', handlers.onDeleted);
  socket.on('download:meta', handlers.onMeta);
  if (handlers.onFileCount) socket.on('download:files', handlers.onFileCount);
  if (handlers.onTheme) socket.on('download:theme', handlers.onTheme);
  if (handlers.onRenamed) socket.on('download:renamed', handlers.onRenamed);
  socket.on('stats', handlers.onStats);
  if (handlers.onQueueChanged) socket.on('queue:changed', handlers.onQueueChanged);
  if (handlers.onDiskHold) socket.on('disk:hold', handlers.onDiskHold);

  socket.on('connect_error', (error) => {
    console.error('WebSocket connection error:', error);
  });

  return socket;
}

export function disconnectSocket(): void {
  if (socket) {
    socket.disconnect();
    socket = null;
  }
}
