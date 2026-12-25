/* Plays the scene once. Time runs only while somebody can see it, and nothing is drawn when
   nothing moves. It knows no DOM, so a test can turn the clock by hand. */

import { SCENE_END } from "./timing";

export type Frames = {
  request: (draw: (now: number) => void) => number;
  cancel: (id: number) => void;
};
export type Player = {
  /** From the start. With `calm` it goes straight to the finished picture. */
  play: (calm: boolean) => void;
  /** Nobody can see it: time stands still until it is seen again. */
  seen: (yes: boolean) => void;
  /** The size changed: draws the same moment again at once, also while nobody looks. */
  redraw: () => void;
  /** Something wants to move although the scene may be over. */
  nudge: () => void;
  end: () => void;
};

/** `draw` answers true when it wants another picture although the scene stands still. */
export function createPlayer(draw: (t: number) => boolean, frames: Frames): Player {
  let t = 0;
  let playing = false;
  let visible = true;
  let waiting: number | null = null;
  let last: number | null = null;

  const pause = (): void => {
    if (waiting !== null) frames.cancel(waiting);
    waiting = null;
    last = null;
  };
  const wake = (): void => {
    if (waiting === null && visible) waiting = frames.request(step);
  };
  function step(now: number): void {
    waiting = null;
    // A picture that comes very late slows the scene down. It must not jump over the stamp.
    if (playing && last !== null) t = Math.min(SCENE_END, t + Math.min(0.1, (now - last) / 1000));
    last = now;
    if (t >= SCENE_END) playing = false;
    if (draw(t) || playing) wake();
    else last = null;
  }

  return {
    play(calm) {
      pause();
      t = calm ? SCENE_END : 0;
      playing = !calm;
      draw(t);
      if (playing) wake();
    },
    seen(yes) {
      visible = yes;
      if (yes) wake();
      else pause();
    },
    redraw: () => void draw(t),
    nudge: wake,
    end: pause,
  };
}
