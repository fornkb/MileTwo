/* The filters of the queue live in the address, so a reload and the back button keep them. */

import type { QueueFacets, QueueFilters, Tab } from "../api/types";
import { LANGS, REASONS } from "../shared/words";

type Option = readonly [value: string, name: string];
export type FilterName = "state" | "reason" | "brand" | "city" | "lang" | "owner" | "flag" | "source";
export type View = { tab: Tab; q: string } & Record<FilterName, string>;

const FLAGS: Record<string, QueueFilters> = {
  slot: { needs_slot: true },
  second: { second_attempt: true },
  nobody: { attempt_disputed: true },
};
const same = (values: string[]): Option[] => values.map((value) => [value, value]);

/** The filters in the order of the box, each with its choices. */
export function filterList(facets: QueueFacets | undefined, staff: boolean): [FilterName, string, Option[]][] {
  return [
    ["state", "State", [["NEEDS_HUMAN", "Needs a person"], ["NO_CHAT", "Not contacted"], ["OPENED", "No reply yet"], ["COLLECTING", "Talking"], ["AWAITING_CONFIRMATION", "Offer sent"], ["WRITING", "Being booked"], ["RESOLVED", "Done"], ["OPTED_OUT", "Opted out"]]],
    ["reason", "Reason", Object.entries(REASONS)],
    ["brand", "Brand", same(facets?.brands ?? [])],
    ["city", "City", same(facets?.cities ?? [])],
    ["lang", "Language", Object.entries(LANGS)],
    ["owner", "Who answers", [["ai", "Automatic"], ["me", "You"], ["human", "A person"]]],
    ["flag", "Marked", [["slot", "No delivery booked"], ["second", "2nd attempt"], ["nobody", "Says nobody came"]]],
    // A visitor only has parcels of one source, so there is nothing to choose.
    ...(staff ? [["source", "Source", [["pilot", "Live"], ["demo", "Sample"], ["eval", "Judge tests"]]] as [FilterName, string, Option[]]] : []),
  ];
}

const NAMES: FilterName[] = ["state", "reason", "brand", "city", "lang", "owner", "flag", "source"];
const TABS: Tab[] = ["needs_human", "active", "resolved", "all"];

/** `home` is the tab without a choice: what waits for the staff, and all five for a visitor. */
export function readView(search: string, home: Tab = "needs_human"): View {
  const query = new URLSearchParams(search);
  const read = (name: string): string => query.get(name) ?? "";
  const tab = TABS.find((each) => each === read("tab")) ?? home;
  const filters = Object.fromEntries(NAMES.map((name) => [name, read(name)])) as Record<FilterName, string>;
  return { tab, q: read("q"), ...filters };
}

export function writeView(view: View, home: Tab = "needs_human"): string {
  const query = new URLSearchParams();
  if (view.tab !== home) query.set("tab", view.tab);
  for (const name of ["q", ...NAMES] as const) if (view[name]) query.set(name, view[name]);
  return query.toString();
}

export const clearView = (view: View): View => ({ ...view, ...readView(""), tab: view.tab });
export const usedFilters = (view: View): FilterName[] => NAMES.filter((name) => view[name] !== "");

/** Only what an AWB can hold. Anything else would find nothing, so it asks for nothing. */
export function awbPart(typed: string): string | undefined {
  const text = typed.replace(/\s/g, "").slice(0, 64);
  if (text === "") return undefined;
  return /^[!-~]+$/.test(text) ? text : "?";
}

export function toFilters(view: View): QueueFilters {
  return {
    state: view.state || undefined,
    reason: view.reason || undefined,
    brand: view.brand || undefined,
    city: view.city || undefined,
    language: view.lang || undefined,
    owner: (view.owner || undefined) as QueueFilters["owner"],
    source: (view.source || undefined) as QueueFilters["source"],
    awb: awbPart(view.q),
    ...FLAGS[view.flag],
  };
}
