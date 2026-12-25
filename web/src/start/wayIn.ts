/* The way from the start page to the customer's side or to the desk. A visitor needs no
   sign-up, but the server has to know them, and a sleeping free server takes about a minute. */

import { useEffect, useRef, useState } from "react";
import { useLocation } from "wouter";
import { ApiFailure } from "../api/client";
import { useEnter, useSession } from "../api/session";

export type Goal = "try" | "desk";
/** The button that was pressed. What happens is said beside it. */
export type Spot = "hero" | "door";
export type Way = {
  goal: Goal;
  spot: Spot;
  state: "going" | "slow" | "failed";
  text: string;
};

const SLOW_MS = 6_000;

export const GOING: Record<Goal, string> = {
  try: "Getting your parcel ready",
  desk: "Opening the desk",
};
const FIRST_NOTE: Record<Goal, string> = {
  try: "We create it in the courier’s test system.",
  desk: "We create your sample parcels in the courier’s test system.",
};
const SLOW_NOTE = "The server was asleep. It can take a minute to wake up.";

const inTime = (seconds: number | null): string => {
  if (seconds === null) return "in a few minutes";
  return seconds <= 60 ? "in a minute" : `in ${Math.ceil(seconds / 60)} minutes`;
};

/** What went wrong, in plain words, and what to do about it. */
export function failureText(error: unknown): string {
  if (!(error instanceof ApiFailure)) return "That did not work. Please try again.";
  if (error.offline) return "We could not reach the server. Check your connection and try again.";
  if (error.status === 429) {
    return `Too many people are trying this right now. Please try again ${inTime(error.retryAfter)}.`;
  }
  if (error.code === "demo_unavailable") return "Sample parcels are not set up on this server yet.";
  if (error.status === 503) {
    return `The server is not ready yet. Please try again ${inTime(error.retryAfter)}.`;
  }
  return "That did not work. Please try again.";
}

export function useWayIn(): { way: Way | null; go: (goal: Goal, spot: Spot) => void } {
  const session = useSession();
  const enter = useEnter();
  const [, navigate] = useLocation();
  const [way, setWay] = useState<Way | null>(null);
  const busy = useRef(false);
  const here = useRef(true);
  useEffect(() => {
    here.current = true;
    return () => {
      here.current = false;
    };
  }, []);

  async function go(goal: Goal, spot: Spot): Promise<void> {
    if (busy.current) return;
    busy.current = true;
    const say = (state: Way["state"], text: string): void => {
      if (here.current) setWay({ goal, spot, state, text });
    };
    say("going", FIRST_NOTE[goal]);
    const slow = setTimeout(() => say("slow", SLOW_NOTE), SLOW_MS);
    try {
      // Without a network the question below would wait silently for its return.
      if (!navigator.onLine) throw new ApiFailure(0, "offline", "No connection.");
      // Asked again on purpose: another tab may have signed in as staff since.
      const known = (await session.refetch({ throwOnError: true })).data ?? null;
      // Staff keep their sign-in. The customer's side asks them before it ends that.
      if (known === null) await enter();
      if (goal === "try") await import("../chat/CustomerSide").catch(() => undefined);
      if (!here.current) return; // they went somewhere else meanwhile
      if (goal === "try") navigate("/try", { transition: true });
      else navigate("/desk");
    } catch (error) {
      say("failed", failureText(error));
    } finally {
      clearTimeout(slow);
      busy.current = false;
    }
  }
  return { way, go: (goal, spot) => void go(goal, spot) };
}
