/* What a click on the settings page changes. Pure functions, so the rules can be tested. */

import type { ApiFailure } from "../api/client";
import type { Settings, SettingsPatch } from "../api/types";

/** Only the fields that were changed, so two people who save at the same time both keep theirs. */
export type Change = SettingsPatch;
export type BrandChange = NonNullable<Change["brands"]>[number];

/** The settings as they will be. The screen shows this while the server still saves. */
export function withChange(now: Settings, change: Change): Settings {
  const minutes = (old: Settings["remind_after_minutes"], value: number | null | undefined) =>
    value === undefined ? old : { ...old, value };
  const enabled = change.ai_enabled ?? now.ai.enabled;
  return {
    ...now,
    mode: change.mode ?? now.mode,
    ai: { ...now.ai, enabled, in_use: enabled && now.ai.allowed_here },
    remind_after_minutes: minutes(now.remind_after_minutes, change.remind_after_minutes),
    hand_over_after_minutes: minutes(now.hand_over_after_minutes, change.hand_over_after_minutes),
    brands: now.brands.map((rules) => {
      const { tone, turn_on = [], turn_off = [] } = change.brands?.find((each) => each.brand === rules.brand) ?? {};
      const switched = <T extends Entry>(all: T[], list: T[]): T[] =>
        all.filter((each) => !turn_off.includes(each) && (list.includes(each) || turn_on.includes(each)));
      return {
        ...rules,
        tone: tone ?? rules.tone,
        languages: switched(now.all_languages, rules.languages),
        actions: switched(now.all_actions, rules.actions),
      };
    }),
  };
}

type Entry = NonNullable<BrandChange["turn_on"]>[number];
/** Names one entry only. A whole list would bring back what somebody else has just taken out.
    Null when nothing would be left. */
export function flipped<T extends Entry>(list: T[], entry: T): Pick<BrandChange, "turn_on" | "turn_off"> | null {
  if (!list.includes(entry)) return { turn_on: [entry] };
  return list.length > 1 ? { turn_off: [entry] } : null;
}

/** A whole number of minutes that the server takes, or null. */
export function readMinutes(typed: string): number | null {
  const minutes = /^\d{1,4}$/.test(typed.trim()) ? Number(typed) : 0;
  return minutes >= 1 && minutes <= 1440 ? minutes : null;
}

export function notSaved(failure: ApiFailure | null): string {
  if (failure === null) return "Not saved. Please try again.";
  if (failure.offline) return "We do not know if this was saved. No answer arrived. The page shows the last settings we read.";
  return `Not saved. ${failure.message}`;
}

/** "21:00-09:00" as the server writes it. Only for people whose messages wait for it. */
export function quietText({ window, applies, quiet_now }: Settings["quiet_hours"]): string {
  if (!applies || window === null) return "";
  const [start, end] = window.split("-");
  return `First messages wait from ${start} to ${end}, India time.${quiet_now ? " It is quiet now." : ""} These hours are fixed on the server.`;
}
