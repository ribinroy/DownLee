// Opens the add dialog (GlobalAdd, mounted by Layout) with a link filled in,
// from anywhere - a download's row offering another quality, for one.
const EVENT = 'downlee:add-url';

export function openAddUrl(url: string) {
  window.dispatchEvent(new CustomEvent(EVENT, { detail: url }));
}

export function onAddUrl(listener: (url: string) => void): () => void {
  const handler = (e: Event) => listener((e as CustomEvent<string>).detail);
  window.addEventListener(EVENT, handler);
  return () => window.removeEventListener(EVENT, handler);
}
