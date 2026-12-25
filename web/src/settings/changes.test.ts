import { expect, it } from "vitest";
import { ApiFailure } from "../api/client";
import type { Settings } from "../api/types";
import { flipped, notSaved, quietText, readMinutes, withChange } from "./changes";

const settings: Settings = {
  source: "demo",
  mode: "autonomous",
  ai: { enabled: true, allowed_here: true, in_use: true },
  remind_after_minutes: { value: null, default: 60 },
  hand_over_after_minutes: { value: 30, default: 60 },
  quiet_hours: { window: null, timezone: "Asia/Kolkata", applies: false, quiet_now: false },
  brands: [
    { brand: "Neem & Co", tone: "friendly", languages: ["en", "hi"], actions: ["reattempt"], is_default: false },
    { brand: "Tulsi Home", tone: "formal", languages: ["en"], actions: ["rto"], is_default: false },
  ],
  all_languages: ["en", "hi", "hi-Latn", "ta"],
  all_actions: ["reattempt", "address", "payment_mode", "rto"],
  notes: [],
};

it("shows a change at once and leaves everything else as it is", () => {
  const next = withChange(settings, { brands: [{ brand: "Neem & Co", tone: "formal" }] });
  expect(next.brands[0]).toEqual({ ...settings.brands[0], tone: "formal" });
  expect(next.brands[1]).toEqual(settings.brands[1]);
  expect(next.mode).toBe("autonomous");
  expect(withChange(settings, { mode: "paused" }).mode).toBe("paused");
  expect(withChange(settings, { remind_after_minutes: 15 }).remind_after_minutes).toEqual({ value: 15, default: 60 });
});

it("never shows AI as on where the server has none", () => {
  const without = { ...settings, ai: { enabled: false, allowed_here: false, in_use: false } };
  expect(withChange(without, { ai_enabled: true }).ai.in_use).toBe(false);
  expect(withChange(settings, { ai_enabled: false }).ai.in_use).toBe(false);
});

it("does not take the last language away", () => {
  expect(flipped(["en", "hi"], "hi")).toEqual({ turn_off: ["hi"] });
  expect(flipped(["en"], "ta")).toEqual({ turn_on: ["ta"] });
  expect(flipped(["en"], "en")).toBeNull();
});

it("switches one entry and keeps the order of the server", () => {
  const switched = (brand: string, change: object) => withChange(settings, { brands: [{ brand, ...change }] }).brands.find((each) => each.brand === brand);
  expect(switched("Tulsi Home", { turn_on: ["ta"] })?.languages).toEqual(["en", "ta"]);
  expect(switched("Tulsi Home", { turn_on: ["reattempt"] })).toMatchObject({ languages: ["en"], actions: ["reattempt", "rto"], tone: "formal" });
  expect(switched("Neem & Co", { turn_off: ["en"] })?.languages).toEqual(["hi"]);
});

it("takes whole minutes from 1 to 1440 only", () => {
  expect(["1", "60", "1440"].map(readMinutes)).toEqual([1, 60, 1440]);
  for (const typed of ["", "0", "1441", "-5", "2.5", "1e2", "99999"]) expect(readMinutes(typed)).toBeNull();
});

it("says what a failed save means", () => {
  expect(notSaved(new ApiFailure(0, "offline", "No connection."))).toMatch(/^We do not know if this was saved/);
  expect(notSaved(new ApiFailure(422, "unknown_brand", "None of your parcels has this brand."))).toBe("Not saved. None of your parcels has this brand.");
});

it("speaks of quiet hours only to people whose messages wait for them", () => {
  expect(quietText(settings.quiet_hours)).toBe("");
  expect(quietText({ window: "21:00-09:00", timezone: "Asia/Kolkata", applies: true, quiet_now: true })).toBe("First messages wait from 21:00 to 09:00, India time. It is quiet now. These hours are fixed on the server.");
});
