import { describe, it, expect, afterEach } from 'vitest';
import { isTyping, listKey, neighbour, overlayOpen, scrollDelta, takesEnter, type ListKey } from './listKeys';

const press = (key: string, init: KeyboardEventInit = {}) => listKey(new KeyboardEvent('keydown', { key, ...init }));

describe('listKey', () => {
  it.each<[string, ListKey]>([
    ['ArrowDown', 'down'], ['j', 'down'], ['ArrowUp', 'up'], ['k', 'up'], ['Enter', 'play'], ['F2', 'rename'],
    ['r', 'retry'], ['s', 'stop'], ['o', 'folder'], ['Delete', 'delete'], ['/', 'search'], ['?', 'help'], ['Escape', 'leave'],
  ])('%s is %s', (key, action) => expect(press(key)).toBe(action));

  it('caps lock does not matter; anything else is no shortcut', () => {
    expect(press('J')).toBe('down');
    expect(press('x')).toBeNull();
    expect(press(' ')).toBeNull();
    expect(press('Tab')).toBeNull();
  });

  it('leaves the browser its own shortcuts', () => {
    for (const held of [{ ctrlKey: true }, { metaKey: true }, { altKey: true }]) {
      for (const key of ['r', 's', 'j', '/', '?', 'ArrowDown', 'Delete', 'Enter']) expect(press(key, held)).toBeNull();
    }
    expect(press('Delete', { shiftKey: true })).toBeNull();
    expect(press('R', { shiftKey: true })).toBeNull();
  });

  it('/ and ? are told by the character, however the layout types them', () => {
    expect(press('/', { shiftKey: true, code: 'Digit7' })).toBe('search');   // German
    expect(press('?', { shiftKey: true, code: 'Minus' })).toBe('help');
    expect(press('/', { ctrlKey: true, altKey: true, modifierAltGraph: true, code: 'KeyQ' })).toBe('search');   // Brazilian
  });

  it('letters: by what a Latin layout types, by position on one with other letters', () => {
    expect(press('о', { code: 'KeyJ' })).toBe('down');   // Cyrillic
    expect(press('К', { code: 'KeyR' })).toBe('retry');
    expect(press('j', { code: 'KeyC' })).toBe('down');   // Dvorak
    expect(press('h', { code: 'KeyJ' })).toBeNull();
    expect(press('ó', { code: 'KeyO', modifierAltGraph: true })).toBeNull();   // Polish AltGr+O
  });

  it('ignores what an input method is composing', () => {
    expect(press('Enter', { isComposing: true })).toBeNull();
    expect(press('j', { keyCode: 229 })).toBeNull();
  });
});

describe('what the keys leave alone', () => {
  afterEach(() => { document.body.innerHTML = ''; });
  const el = (html: string) => { document.body.innerHTML = html; return document.body.firstElementChild!; };

  it('fields take their own keys, buttons and links their own Enter', () => {
    expect(['<input>', '<textarea></textarea>', '<select></select>', '<button></button>', '<div></div>'].map(h => isTyping(el(h))))
      .toEqual([true, true, true, false, false]);
    expect(isTyping(null)).toBe(false);
    expect(takesEnter(el('<button><i></i></button>').firstElementChild)).toBe(true);
    expect(takesEnter(el('<a href="/x">x</a>'))).toBe(true);
    expect(takesEnter(el('<div tabindex="0"></div>'))).toBe(false);
  });

  it('anything open over the page counts', () => {
    expect(overlayOpen()).toBe(false);
    for (const html of ['<div role="dialog"></div>', '<div role="alertdialog"></div>', '<div role="menu"></div>', '<div data-blocks-keys></div>']) {
      el(html);
      expect(overlayOpen()).toBe(true);
    }
  });

  // The shortcuts find an open dialog by its role, so one without it would let
  // Delete through to the list behind it.
  it('every full-page layer of the app names itself a dialog', () => {
    const sources = import.meta.glob<string>('../components/*.tsx', { query: '?raw', import: 'default', eager: true });
    const layers = Object.entries(sources).filter(([file, src]) => !file.includes('.test.') && src.includes('fixed inset-0'));
    expect(layers.length).toBeGreaterThan(8);
    expect(layers.filter(([, src]) => !/role="(alert)?dialog"/.test(src)).map(([file]) => file))
      .toEqual(['../components/GlobalAdd.tsx']);   // the drag-and-drop overlay
  });
});

describe('neighbour', () => {
  it('is the next row still listed, else the one before, else the first', () => {
    expect(neighbour([1, 2, 3, 4], [1, 3, 4], 2)).toBe(3);
    expect(neighbour([1, 2, 3, 4], [1, 4], 2)).toBe(4);
    expect(neighbour([1, 2, 3], [1, 2], 3)).toBe(2);
    expect(neighbour([1, 2], [8, 9], 1)).toBe(8);
    expect(neighbour([1], [], 1)).toBeNull();
  });
});

describe('scrollDelta', () => {
  it('scrolls only as far as needed, and never past the start of a tall row', () => {
    expect(scrollDelta({ top: 100, bottom: 200 }, 70, 800)).toBe(0);
    expect(scrollDelta({ top: 20, bottom: 120 }, 70, 800)).toBe(-50);
    expect(scrollDelta({ top: 750, bottom: 850 }, 70, 800)).toBe(50);
    expect(scrollDelta({ top: 100, bottom: 2000 }, 70, 800)).toBe(30);
  });
});
