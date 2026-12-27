import { describe, it, expect } from 'vitest';
import { groupTabs, isSettingsTabVisible, toggleHiddenTab, VISIBILITY_TAB } from './settingsTabs';

describe('isSettingsTabVisible', () => {
  it('shows everything while unlocked, the visibility tab and hidden tabs included', () => {
    expect(isSettingsTabVisible('vps', ['vps'], true)).toBe(true);
    expect(isSettingsTabVisible(VISIBILITY_TAB, [], true)).toBe(true);
  });

  it('while locked, drops hidden tabs and always the visibility tab', () => {
    expect(isSettingsTabVisible('vps', ['vps'], false)).toBe(false);
    expect(isSettingsTabVisible('cookies', ['vps'], false)).toBe(true);
    expect(isSettingsTabVisible(VISIBILITY_TAB, [], false)).toBe(false);
  });
});

describe('toggleHiddenTab', () => {
  it('adds a tab at the end and removes it again, leaving the others in order', () => {
    expect(toggleHiddenTab(['a', 'b'], 'c')).toEqual(['a', 'b', 'c']);
    expect(toggleHiddenTab(['a', 'b', 'c'], 'b')).toEqual(['a', 'c']);
  });

  it('does not change the list it was given', () => {
    const list = ['a'];
    toggleHiddenTab(list, 'b');
    expect(list).toEqual(['a']);
  });
});

describe('groupTabs', () => {
  it('orders tabs by group, and leaves out a group with none', () => {
    const grouped = groupTabs([{ id: 'vr' }, { id: 'status' }, { id: 'folders' }, { id: 'password' }]);
    expect(grouped.map(g => [g.label, g.tabs.map(t => t.id)])).toEqual([
      ['General', ['password', 'status']],
      ['Library', ['folders', 'vr']],
    ]);
  });
});
