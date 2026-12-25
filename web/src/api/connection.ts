/* Do we reach our server? Old data stays on the screen with the time of the last answer. */

import { useSyncExternalStore } from "react";

export type Connection = { ok: boolean; lastAnswer: number };

let now: Connection = { ok: true, lastAnswer: Date.now() };
const listeners = new Set<() => void>();

function set(next: Connection): void {
  const changed = next.ok !== now.ok;
  now = next;
  if (changed) for (const tell of listeners) tell();
}

export const connection = {
  works: (): void => set({ ok: true, lastAnswer: Date.now() }),
  lost: (): void => set({ ok: false, lastAnswer: now.lastAnswer }),
  read: (): Connection => now,
  subscribe(tell: () => void): () => void {
    listeners.add(tell);
    return () => listeners.delete(tell);
  },
};

export const useConnection = (): Connection =>
  useSyncExternalStore(connection.subscribe, connection.read, connection.read);
