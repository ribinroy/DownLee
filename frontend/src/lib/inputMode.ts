// Whether the keyboard is moving through the list. Scrolling by key slides rows
// under a mouse that isn't moving, and those must not open their hover preview.

let keys = false;

/** A real move, not the event browsers send when the page scrolls under the pointer. */
const onMove = (e: PointerEvent) => {
  if (e.movementX !== 0 || e.movementY !== 0) endKeys();
};

function endKeys() {
  keys = false;
  window.removeEventListener('pointermove', onMove, true);
  window.removeEventListener('pointerdown', endKeys, true);
}

export function startKeys() {
  if (keys) return;
  keys = true;
  window.addEventListener('pointermove', onMove, true);
  window.addEventListener('pointerdown', endKeys, true);
}

export const keysInUse = () => keys;
