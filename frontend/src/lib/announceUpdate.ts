import type { YtdlpUpdate } from '../api';
import { updateToast } from '../utils/ytdlpUpdate';
import { notify } from './notify';

let announced: string | null = null;

/** Says how a yt-dlp update ended - once, however many places followed it. */
export function announceUpdate(last: NonNullable<YtdlpUpdate['last']>) {
  if (last.at === announced) return;
  announced = last.at;
  notify(updateToast(last));
}
