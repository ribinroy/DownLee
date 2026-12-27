import { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { qk } from '../api/queryKeys';
import { subtitleSourceKey, type SubtitleSource } from '../api/subtitles';
import { getSeekPreviewUrl, hasSeekPreviews, requestSeekPreviews } from '../api/seekPreviews';
import type { PreviewFrame } from '../utils/player';

/**
 * The seek bar's pictures. Polls while the server is still making them - the
 * polling is what keeps it going, so unmounting (or a hidden tab, where
 * React Query pauses intervals) stops the work. Pictures are preloaded and only
 * reported once they have, so the bar never shows a half-loaded or broken one.
 * Quiet on errors: the bar just shows the time.
 */
export function useSeekPreviews(source: SubtitleSource | undefined, enabled: boolean, getTime: () => number) {
  const wanted = enabled && hasSeekPreviews(source);
  const { data } = useQuery({
    queryKey: qk.seekPreviews(source ? subtitleSourceKey(source) : ''),
    queryFn: () => requestSeekPreviews(source!, getTime()),
    enabled: wanted,
    // The cleanup job may have emptied the cache since the last open
    staleTime: 0,
    gcTime: 0,
    refetchInterval: (q) => {
      if (q.state.status === 'error') return q.state.errorUpdateCount < 5 ? 5000 : false;
      const state = q.state.data?.state;
      return state === 'working' ? 2000 : state === 'waiting' ? 10_000 : false;
    },
  });

  const [loaded, setLoaded] = useState<Record<string, string>>({});
  const asked = useRef(new Set<string>());
  const version = wanted ? data?.version ?? null : null;
  useEffect(() => {
    if (!version || !source || !data) return;
    for (const { n } of data.frames) {
      const key = `${version}:${n}`;
      if (asked.current.has(key)) continue;
      asked.current.add(key);
      const img = new Image();
      const url = getSeekPreviewUrl(source, n, version);
      img.onload = () => setLoaded(prev => ({ ...prev, [key]: url }));
      img.src = url;
    }
  }, [data, version, source]);

  const frames = useMemo<PreviewFrame[]>(() => (version ? data?.frames ?? [] : []).flatMap(({ n, at }) => {
    const url = loaded[`${version}:${n}`];
    return url ? [{ at, url }] : [];
  }), [data, version, loaded]);
  return { frames, interval: data?.interval ?? 0 };
}
