import { describe, it, expect } from 'vitest';
import { makeDownload } from '../test/fixtures';
import { isConverting, qualityLabel } from './audio';

const audio = { format: 'mp3', quality: 'best' } as const;

describe('audio helpers', () => {
  it('only a running audio download past 99% is converting', () => {
    expect(isConverting(makeDownload({ audio, progress: 99 }))).toBe(true);
    expect(isConverting(makeDownload({ audio, progress: 98.9 }))).toBe(false);
    expect(isConverting(makeDownload({ audio, progress: 99, status: 'stopped' }))).toBe(false);
    expect(isConverting(makeDownload({ progress: 99.5 }))).toBe(false);
  });
  it('names a quality', () => {
    expect([qualityLabel('best'), qualityLabel('192')]).toEqual(['Best', '192 kbps']);
  });
});
