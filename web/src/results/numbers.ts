/* What the server's numbers say, in words. Pure functions, so each sentence can be tested.
   A number we do not have is never a zero, and a new booking is never called a delivery. */

import type { Breakdown, Metric, Metrics, Place, Source } from "../api/types";
import { dayText, languageName, plural, REASONS, waited } from "../shared/words";

/** One line of "All measures". `gap`: nobody measures this. */
export type Fact = { name: string; value: string; base: string; gap?: boolean };

/* ---------------------------------------------------------------- days */

export type Range = "7" | "1" | "30";
/** The first and the last day. `today` is the calendar day in India. */
export function daysOf(range: Range, today: string): [from: string, to: string] {
  const first = new Date(`${today}T00:00:00Z`);
  first.setUTCDate(first.getUTCDate() - (Number(range) - 1));
  return [first.toISOString().slice(0, 10), today];
}
export const daysText = (from: string, to: string): string =>
  from === to ? dayText(to) : `${dayText(from)} to ${dayText(to)}`;

/* ---------------------------------------------------------------- where the numbers come from */

const ONE_SOURCE: Record<Source, string> = {
  demo: "Sample parcels. No real customer is counted here.",
  pilot: "Live parcels. Samples and tests are not counted here.",
  eval: "Judge tests. No parcel of the desk is counted here.",
};
const SOURCE_NAMES: Record<Source, string> = { demo: "samples", pilot: "live parcels", eval: "judge tests" };

export function sourceText(sources: Source[]): string {
  const [only, ...others] = sources;
  if (only === undefined) return "We do not know where these parcels come from.";
  if (others.length === 0) return ONE_SOURCE[only];
  return `Counted together: ${sources.map((each) => SOURCE_NAMES[each]).join(" and ")}. This is not a result of live work.`;
}

/* ---------------------------------------------------------------- one number */

/** "61%" or "N/A". The counts always stand beside it. A share that is not quite all or nothing keeps its decimal. */
export function shareText({ value, denominator, available }: Metric): string {
  if (!available) return "Unknown";
  if (value === null || !denominator) return "N/A";
  const whole = Math.round(value);
  const flattering = (whole === 100 && value < 100) || (whole === 0 && value > 0);
  return `${flattering ? value.toFixed(1) : whole}%`;
}

const minutesText = ({ value, available }: Metric): string => {
  if (!available) return "Unknown";
  if (value === null) return "N/A";
  return value < 1 ? "Under 1 min" : waited(value * 60);
};

/** Only what there is to say. A zero says nothing here. */
const sentences = (parts: (string | false)[]): string => parts.filter(Boolean).join(" ");
const countOf = (metric: Metric, name: string): number => metric.counts?.[name] ?? 0;

function share(name: string, metric: Metric, counted: string, nothing: string, more = ""): Fact {
  if (!metric.available) return missing(name, metric);
  if (metric.value === null || !metric.denominator) return { name, value: "N/A", base: sentences([nothing, more]) };
  const base = `${metric.numerator ?? "?"} of ${metric.denominator} ${counted}`;
  return { name, value: shareText(metric), base: sentences([base, more]) };
}

/** The server knows why it cannot say this. We only pass its sentence on. */
const missing = (name: string, metric: Metric): Fact => ({
  name,
  value: "Unknown",
  base: metric.note ?? "Not measured.",
  gap: true,
});

function time(name: string, metric: Metric, counted: string, nothing: string): Fact {
  if (!metric.available) return missing(name, metric);
  const without = countOf(metric, "missing_times");
  const wrong = countOf(metric, "clock_errors");
  const left = sentences([
    without > 0 && `${without} left out: no time was recorded.`,
    wrong > 0 && `${wrong} left out: the times cannot be right.`,
  ]);
  if (metric.value === null) return { name, value: "N/A", base: left || nothing };
  return { name, value: minutesText(metric), base: sentences([`${plural(metric.numerator ?? 0, "parcel")}. ${counted}`, left]) };
}

function firstContact(metric: Metric): Fact {
  const late = countOf(metric, "late");
  const never = countOf(metric, "missing");
  const quiet = countOf(metric, "quiet_hours");
  const young = countOf(metric, "too_new");
  const out = countOf(metric, "opted_out");
  const wrong = countOf(metric, "clock_errors");
  return share(
    "Contacted within 30 minutes",
    metric,
    metric.denominator === 1 ? "that is old enough to measure." : "that are old enough to measure.",
    "No parcel is old enough to measure.",
    sentences([
      late > 0 && `${late} late.`,
      never > 0 && `${never} not contacted.`,
      quiet > 0 && `${quiet} of these fell into the quiet hours.`,
      young > 0 && `${young} too new to measure.`,
      out > 0 && `${out} had opted out before.`,
      wrong > 0 && `${wrong} left out: the times cannot be right.`,
    ]),
  );
}

export function factsOf(m: Metrics): Fact[] {
  const none = "No delivery failed in these days.";
  const silent = "Nobody was contacted.";
  const parcels = m.shipments.value === 1 ? "parcel." : "parcels.";
  return [
    share("Contacted", m.contacted, `${parcels} The first message was posted, which does not prove that it was read.`, none),
    firstContact(m.contact_sla),
    share("Replied", m.replied, "contacted.", silent),
    share("Resolved", m.resolved, `${parcels} Stamped by the courier, opted out, or ended politely.`, none),
    share("Rescued", m.rescued, "contacted. A new time, address or payment that the courier has. Not a delivery yet.", silent),
    time("Median time to resolve", m.time_to_resolve, "The target is under 2 hours.", "Nothing is resolved yet."),
    time("Median time from first contact", m.contact_to_resolve, "The same, counted from our first message.", "Nothing is resolved yet."),
    time("Median time to proven change", m.time_to_write, "The same, only for parcels that a change resolved.", "No change is proven yet."),
    share("Delivered", m.delivered, "parcels. Reported by the courier.", none),
    costOf(m.cost),
  ];
}

function costOf(given: Metric): Fact {
  const name = "Cost for each rescue";
  // The server's short word for the first message means nothing to a reader.
  const metric = { ...given, note: given.note?.replace("an opener", "a first outreach message") ?? null };
  if (!metric.available) return missing(name, metric);
  if (metric.value === null) return { name, value: "N/A", base: metric.note ?? "Nothing is rescued yet." };
  const small = metric.value > 0 && metric.value < 0.01; // it is not free
  return { name, value: small ? "Under ₹0.01" : `₹${metric.value.toFixed(2)}`, base: metric.note ?? "" };
}

export function headline(m: Metrics): string {
  const all = m.shipments.value;
  if (!m.shipments.available || all === null) return "The number of parcels is unknown.";
  if (all === 0) return "No failed deliveries in these days.";
  if (!m.rescued.available || m.rescued.numerator === null) return `${plural(all, "failed delivery", "failed deliveries")}.`;
  return `${m.rescued.numerator} of ${plural(all, "parcel")} rescued.`;
}

/* ---------------------------------------------------------------- by reason, by language */

export type Line = { key: string; name: string; parcels: number; replied: string; rescued: string };

const counted = ({ available, numerator, denominator }: Metric): string =>
  !available ? "Unknown" : denominator ? `${numerator ?? "?"} of ${denominator}` : "N/A";

export const linesOf = (rows: Breakdown[], nameOf: (key: string) => string): Line[] =>
  rows.map((row) => ({
    key: row.key,
    name: nameOf(row.key),
    parcels: row.shipments,
    replied: counted(row.replied),
    rescued: counted(row.rescued),
  }));
export const reasonLine = (key: string): string => REASONS[key] ?? "Another reason";
export const languageLine = (key: string): string => (key === "unknown" ? "Not known yet" : languageName(key));

/* ---------------------------------------------------------------- where every parcel is */

export const PLACES: Record<Place, string> = {
  rearranged: "Rescued, delivery not confirmed yet",
  returned: "Goes back to the brand",
  stopped: "Customer opted out",
  person: "With a person",
  talking: "Still talking",
  none: "Not contacted yet",
  closed: "Ended without a change",
};
