/* The keyboard's place. When the button that somebody just pressed goes away or is switched off,
   the browser puts them back at the top of the page. Here the nearest part marked `data-keep`
   takes the focus instead: the element that its value names, or the part itself if it names none.
   When all of that is gone too, as after a change of page, it is the headline. */

type Place = { on: Element; homes: HTMLElement[] };

const homesOf = (on: Element): HTMLElement[] => {
  const homes: HTMLElement[] = [];
  for (let at = on.parentElement; at !== null; at = at.parentElement) {
    if (at.dataset.keep !== undefined) homes.push(at);
  }
  return homes;
};

function nextPlace({ on, homes }: Place): HTMLElement | null {
  const home = homes.find((each) => each.isConnected);
  if (home !== undefined) return home.dataset.keep ? home.querySelector(home.dataset.keep) : home;
  // Switched off, but still there: it comes back in a moment.
  return on.isConnected ? null : document.querySelector("main h1");
}

export function keepFocus(): () => void {
  let place: Place | null = null;
  const note = ({ target }: FocusEvent): void => {
    if (target instanceof Element) place = { on: target, homes: homesOf(target) };
  };
  const elsewhere = ({ target }: PointerEvent): void => {
    if (place !== null && !place.on.contains(target as Node)) place = null;
  };
  const look = (): void => {
    if (place === null || (place.on.isConnected && !place.on.matches(":disabled"))) return;
    const now = document.activeElement;
    if (now !== null && now !== document.body && now !== place.on) return;
    const next = nextPlace(place);
    if (next === null) return; // the new page is still loading
    if (next.tagName === "H1") next.tabIndex = -1;
    next.focus({ preventScroll: true });
  };
  const changes = new MutationObserver(look);
  changes.observe(document.body, { childList: true, subtree: true, attributeFilter: ["disabled"] });
  document.addEventListener("focusin", note);
  document.addEventListener("pointerdown", elsewhere, true);
  return () => {
    changes.disconnect();
    document.removeEventListener("focusin", note);
    document.removeEventListener("pointerdown", elsewhere, true);
  };
}
