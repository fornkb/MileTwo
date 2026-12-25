/* Which days and times can be offered. The server decides in the end, this only saves clicks. */

import type { Slot } from "../api/types";
import { SLOTS } from "../shared/words";

const DAYS_AHEAD = 3;
const HOUR = 3_600_000;
const INDIA = 5.5 * HOUR; // India has no summer time
const ENDS: Record<Slot, number> = { morning: 12, afternoon: 16, evening: 20 };

export type DayChoice = { date: string; sunday: boolean; open: Slot[] };

/** From today to three days ahead, as it is in India at `now` (ms). */
export function dayChoices(now: number): DayChoice[] {
  const local = new Date(now + INDIA); // its UTC fields read as the clock in India
  const hour = local.getUTCHours();
  return Array.from({ length: DAYS_AHEAD + 1 }, (_, ahead) => {
    const day = new Date(local);
    day.setUTCDate(day.getUTCDate() + ahead);
    const sunday = day.getUTCDay() === 0;
    return {
      date: day.toISOString().slice(0, 10),
      sunday,
      open: sunday ? [] : SLOTS.filter((slot) => ahead > 0 || hour < ENDS[slot]),
    };
  });
}

export type Time = { date: string | null; slot: Slot | null };

/** What is still possible of an earlier choice. A day can end while the form is open. */
export function stillOpen(time: Time, days: DayChoice[]): Time {
  const day = days.find((each) => each.date === time.date && each.open.length > 0);
  const slot = time.slot !== null && (day === undefined || day.open.includes(time.slot)) ? time.slot : null;
  return { date: day?.date ?? null, slot };
}
