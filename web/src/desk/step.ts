/* The bottom of a case always holds the one next step. This decides which one, only from what
   the server allows. */

import type { CaseView, Offer, Write } from "../api/types";

export type Step =
  | { kind: "stopped" | "not_started" | "read_only" | "replaced" | "booking" | "recipient" }
  | { kind: "take"; why: "recipient" | "booking" | "automatic" | "doubt" | "suggested" | "settled" | "none" }
  | { kind: "other"; name: string }
  | { kind: "book"; offer: Offer }
  | { kind: "write"; settled: boolean };

/** A verified new delivery or return. After that the server takes no new offer. */
export const isSettled = (view: CaseView): boolean =>
  view.writes.some((write) => write.state === "SUCCEEDED" && (write.action === "reattempt" || write.action === "rto"));

/** The change that a person may look up again with the courier. */
export const checkable = (view: CaseView): Write | null =>
  view.writes.findLast((write) => write.can_verify) ?? null;

export function nextStep(view: CaseView, me: string): Step {
  const { chat, handover } = view;
  if (view.opt_out !== null || chat?.state === "OPTED_OUT") return { kind: "stopped" };
  if (chat === null) return { kind: "not_started" };
  if (!view.can_change) return { kind: "read_only" };
  if (!view.can_write && !chat.check_recipient) return { kind: "replaced" };
  const booking = chat.state === "WRITING";
  if (chat.owner === "ai") {
    const reply = handover.suggested_reply;
    if (chat.check_recipient) return { kind: "take", why: "recipient" };
    if (booking) return { kind: "take", why: "booking" };
    if (checkable(view) !== null) return { kind: "take", why: "doubt" };
    if (!handover.needs_person) return { kind: "take", why: isSettled(view) ? "settled" : "automatic" };
    if (isSettled(view)) return { kind: "take", why: "settled" };
    return { kind: "take", why: reply === null ? "none" : "suggested" };
  }
  if (chat.operator !== me) return { kind: "other", name: chat.operator ?? "Somebody else" };
  if (booking) return { kind: "booking" };
  if (chat.check_recipient) return { kind: "recipient" };
  if (view.offer?.can_confirm) return { kind: "book", offer: view.offer };
  return { kind: "write", settled: isSettled(view) };
}
