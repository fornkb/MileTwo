/* What a person has typed or chosen and not sent yet. It belongs to its case, so it is still
   there after a look at another one. In memory only: it can hold an address. */

import { useSyncExternalStore } from "react";
import { newId, type ApiFailure } from "../api/client";
import type { Slot } from "../api/types";
import type { Doing } from "./words";

export type Mode = "write" | "time" | "address" | "pay" | "back";
export type Address = { line1: string; landmark: string; city: string; pincode: string };
export type Draft = {
  mode: Mode;
  message: string;
  date: string | null;
  slot: Slot | null;
  address: Address | null; // null until the form was touched, then the city of the parcel stands in it
  /** One mark for each thing to send. It stays the same for every retry of it. */
  ids: Record<Mode, string>;
  /** The last action was refused. It stands beside the form that it belongs to. */
  refused: { where: Mode | "bar"; doing: Doing; failure: Pick<ApiFailure, "code" | "status" | "message"> } | null;
};

const fresh = (): Draft => ({
  mode: "write",
  message: "",
  date: null,
  slot: null,
  address: null,
  ids: { write: newId(), time: newId(), address: newId(), pay: newId(), back: newId() },
  refused: null,
});

const drafts = new Map<string, Draft>();
const readers = new Set<() => void>();

let owner = "";
/** Drafts end with their session, so the next person at this screen reads nothing of the last. */
export function keepDraftsOf(session: string): void {
  if (owner === session) return;
  owner = session;
  drafts.clear();
  for (const read of readers) read();
}

export function draftOf(caseId: string): Draft {
  let draft = drafts.get(caseId);
  if (draft === undefined) drafts.set(caseId, (draft = fresh()));
  return draft;
}

export function changeDraft(caseId: string, change: Partial<Draft>): void {
  drafts.set(caseId, { ...draftOf(caseId), ...change });
  for (const read of readers) read();
}

/** It was sent, so the next one gets a new mark. Text typed since then stays. */
export function sent(caseId: string, mode: Mode, message?: string): void {
  const draft = draftOf(caseId);
  const emptied: Partial<Draft> =
    mode === "write"
      ? { message: draft.message === message ? "" : draft.message }
      : { mode: "write", date: null, slot: null, address: null };
  changeDraft(caseId, { ...emptied, ids: { ...draft.ids, [mode]: newId() }, refused: null });
}

const subscribe = (read: () => void): (() => void) => {
  readers.add(read);
  return () => readers.delete(read);
};
export function useDraft(caseId: string): Draft {
  const read = (): Draft => draftOf(caseId);
  return useSyncExternalStore(subscribe, read, read);
}
