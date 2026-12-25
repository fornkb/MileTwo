/* The opening scene as numbers: agree, book, check. sceneAt(t) says where everything is at
   second t and nothing else does. So it can be replayed, stopped or shown at its end, no part
   can get out of step, and a test can look at every moment of it. */

export const SCENE_END = 7;

/** How far t is between two moments, from 0 to 1. */
export const part = (from: number, to: number, t: number): number =>
  Math.min(1, Math.max(0, (t - from) / (to - from)));
export const mix = (a: number, b: number, x: number): number => a + (b - a) * x;
export const soft = (x: number): number => (x < 0.5 ? 4 * x ** 3 : 1 - (-2 * x + 2) ** 3 / 2);
const land = (x: number): number => 1 - (1 - x) ** 4;
const snap = (x: number): number => 1 + 2.4 * (x - 1) ** 3 + 1.4 * (x - 1) ** 2;

export type Place = {
  /** Copies to the side (1 is one whole copy) and the gap that is left, in px. */
  aside: number;
  gap: number;
  z: number;
  turn: number;
  bend: number;
};
export type Look = {
  /** The camera: how close, how steep. */
  camera: { scale: number; y: number; pitch: number; roll: number };
  /** The pad falls onto the table. */
  landed: number;
  white: Place;
  yellow: Place;
  pink: Place;
  /** How much of each writing is there already, from 0 to 1. */
  message: { shown: number; gone: number };
  struck: number;
  date: number;
  slot: number;
  signed: number;
  theirWords: number;
  sentOnce: number;
  emptyLines: number;
  recordDate: number;
  recordSlot: number;
  stamp: { ink: number; scale: number };
  /** The push that the stamp gives the paper and the table. */
  push: number;
  shake: number;
  pen: { shown: number; lift: number; swing: number };
};

export function sceneAt(t: number): Look {
  const camera = soft(part(3.3, 4.45, t));
  const whiteOut = soft(part(3.6, 4.35, t));
  const pinkOut = soft(part(3.85, 4.6, t));
  const lifted = Math.sin(whiteOut * Math.PI);
  const gap = 26 * (1 - snap(part(6.1, 6.5, t)));
  const thud = part(5.62, 5.95, t);
  const hitting = thud > 0 && thud < 1;
  const stamp = part(5.42, 5.62, t) ** 2;
  return {
    camera: {
      scale: mix(1.22, 1, camera),
      y: mix(10, 0, camera),
      pitch: mix(48, 24, camera),
      roll: mix(-13, -3.2, camera),
    },
    landed: land(part(0, 0.75, t)),
    white: { aside: -whiteOut, gap: -gap * whiteOut, z: 9 + lifted * 58, turn: lifted * -7, bend: lifted * 13 },
    yellow: { aside: 0, gap: 0, z: 5, turn: mix(1.4, 0, camera), bend: 0 },
    pink: { aside: pinkOut, gap: gap * pinkOut, z: 1, turn: mix(3, 0, pinkOut), bend: 0 },
    message: { shown: land(part(0.45, 0.85, t)), gone: part(3.5, 3.9, t) },
    struck: soft(part(1.2, 1.6, t)),
    date: part(1.7, 2.15, t),
    slot: part(2.2, 2.5, t),
    signed: soft(part(2.65, 3.45, t)),
    theirWords: part(3.4, 3.6, t),
    sentOnce: part(4.5, 4.7, t),
    emptyLines: 1 - part(4.75, 4.95, t),
    recordDate: part(4.9, 5.25, t),
    recordSlot: part(5.1, 5.35, t),
    stamp: { ink: stamp > 0 ? Math.min(1, 0.15 + stamp) : 0, scale: mix(1.55, 1, stamp) },
    push: hitting ? 1 - 0.02 * (1 - thud) : 1,
    shake: hitting ? Math.sin(thud * 22) * (1 - thud) * 4 : 0,
    pen: {
      shown: Math.max(0, part(0.95, 1.15, t) - part(3.5, 3.85, t)),
      lift: (1 - part(0.95, 1.2, t)) * 70 + part(3.45, 3.85, t) * 170,
      swing: Math.sin(t * 9) * 1.6,
    },
  };
}
