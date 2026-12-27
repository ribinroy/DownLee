import { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { VideoPlayer, type VideoPlayerProps } from './VideoPlayer';
import { trapTab } from '../utils/player';

interface VideoPlayerModalProps extends Pick<VideoPlayerProps, 'subtitles' | 'onError' | 'detail' | 'extraControls' | 'prev' | 'next'> {
  isOpen: boolean;
  onClose: () => void;
  videoUrl: string;
  title: string;
  /** Changing it reloads the video (a retry with a fresh media token). */
  playerKey?: string;
}

/** The player over the whole page, edge to edge: no card, no margins. */
export function VideoPlayerModal({ isOpen, ...rest }: VideoPlayerModalProps) {
  return isOpen ? createPortal(<FullBleedPlayer {...rest} />, document.body) : null;
}

function FullBleedPlayer({ onClose, videoUrl, title, playerKey, ...player }: Omit<VideoPlayerModalProps, 'isOpen'>) {
  const boxRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const handleEscape = (e: KeyboardEvent) => {
      // Leave a headset session or fullscreen first; the next Escape closes.
      if (e.key === 'Escape' && !document.fullscreenElement) onClose();
    };
    document.addEventListener('keydown', handleEscape);
    return () => document.removeEventListener('keydown', handleEscape);
  }, [onClose]);

  // On the document, not the dialog: a menu or panel that closes drops the
  // focus on the body, and the next Tab has to come back in here.
  useEffect(() => {
    const handleTab = (e: KeyboardEvent) => { if (!e.defaultPrevented) trapTab(e, boxRef.current); };
    document.addEventListener('keydown', handleTab);
    return () => document.removeEventListener('keydown', handleTab);
  }, []);

  // The keyboard moves into the player while it is up, and back afterwards.
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    boxRef.current?.focus({ preventScroll: true });
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = '';
      before?.focus?.({ preventScroll: true });
    };
  }, []);

  return (
    <div
      ref={boxRef}
      role="dialog"
      aria-modal="true"
      aria-label={title}
      tabIndex={-1}
      className="fixed inset-x-0 top-0 h-[100dvh] z-[100] bg-black outline-none"
    >
      <VideoPlayer key={playerKey} src={videoUrl} name={title} title={title} onClose={onClose} {...player} />
    </div>
  );
}
