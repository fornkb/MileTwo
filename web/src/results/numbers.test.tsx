import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { Router } from "wouter";
import { ApiFailure } from "../api/client";
import type { Metric, Metrics, MetricsReply } from "../api/types";
import { PROOFS } from "../test/fixtures";
import { daysOf, daysText, factsOf, headline, languageLine, linesOf, reasonLine, shareText, sourceText } from "./numbers";
import { Measures, stateText, Tally } from "./ResultsPage";

const metric = (change: Partial<Metric>): Metric => ({ value: null, numerator: null, denominator: null, unit: "percent", label: "", note: null, available: true, counts: null, ...change });
const share = (numerator: number, denominator: number, counts: Metric["counts"] = null): Metric =>
  metric({ numerator, denominator, counts, value: denominator ? (100 * numerator) / denominator : null });
const minutes = (value: number | null, numerator: number, missing_times = 0, clock_errors = 0): Metric =>
  metric({ value, numerator, denominator: numerator + missing_times + clock_errors, unit: "minutes", counts: { missing_times, clock_errors } });
const unknown = (note: string): Metric => metric({ available: false, note });

function metrics(change: Partial<Metrics> = {}): Metrics {
  return {
    shipments: metric({ value: 48 }),
    contacted: share(46, 48),
    replied: share(28, 46),
    disputed_attempts: share(0, 28),
    resolved: share(19, 48),
    rescued: share(15, 46),
    time_to_resolve: minutes(64, 19),
    contact_to_resolve: minutes(50, 19),
    time_to_write: minutes(70, 17),
    contact_sla: share(35, 38),
    delivered: unknown("The courier has not reported a delivery to us."),
    cost: unknown("Costs are not measured yet."),
    by_reason: [],
    by_language: [],
    ...change,
  };
}
const fact = (name: string, m: Metrics) => factsOf(m).find((each) => each.name === name);
const nothing = metrics({ shipments: metric({ value: 0 }), contacted: share(0, 0), replied: share(0, 0), resolved: share(0, 0), rescued: share(0, 0), contact_sla: share(0, 0), time_to_resolve: minutes(null, 0), contact_to_resolve: minutes(null, 0), time_to_write: minutes(null, 0) });

it("shows a percentage, and the counts beside it", () => {
  expect(shareText(share(46, 48))).toBe("96%");
  expect(fact("Replied", metrics({ replied: share(3, 5) }))).toMatchObject({ value: "60%", base: "3 of 5 contacted." });
  expect(fact("Rescued", metrics({ rescued: share(0, 5) }))?.value).toBe("0%"); // counted, and none
});

it("does not round to all or to nothing", () => {
  expect(shareText(share(299, 300))).toBe("99.7%");
  expect(shareText(share(1, 300))).toBe("0.3%");
  expect(shareText(share(300, 300))).toBe("100%");
});

it("never shows a missing number as a zero, and says why it is missing", () => {
  expect(fact("Delivered", metrics())).toEqual({ name: "Delivered", value: "Unknown", base: "The courier has not reported a delivery to us.", gap: true });
  expect(fact("Cost for each rescue", metrics())?.base).toBe("Costs are not measured yet.");
  for (const each of factsOf(nothing)) expect(each.value).toMatch(/^(N\/A|Unknown)$/);
  expect(fact("Replied", nothing)?.base).toBe("Nobody was contacted.");
});

it("names the numerator, the denominator and what is counted", () => {
  expect(fact("Contacted", metrics())?.base).toMatch(/^46 of 48 parcels\. The first message was posted/);
  expect(fact("Rescued", metrics())).toMatchObject({ value: "33%", base: expect.stringMatching(/^15 of 46 contacted\..*Not a delivery yet\.$/) });
});

it("speaks of one parcel in the singular", () => {
  const one = metrics({ shipments: metric({ value: 1 }), contacted: share(1, 1), rescued: share(0, 1), contact_sla: share(1, 1), time_to_resolve: minutes(0.2, 1) });
  expect(headline(one)).toBe("0 of 1 parcel rescued.");
  expect(fact("Contacted", one)?.base).toMatch(/^1 of 1 parcel\./);
  expect(fact("Contacted within 30 minutes", one)?.base).toBe("1 of 1 that is old enough to measure.");
  expect(fact("Median time to resolve", one)).toMatchObject({ value: "Under 1 min", base: expect.stringMatching(/^1 parcel\./) });
});

it("shows late, missing and quiet-hour contacts, and times that were left out", () => {
  const m = metrics({ contact_sla: share(3, 6, { late: 2, missing: 1, quiet_hours: 1, too_new: 4, opted_out: 0, clock_errors: 0 }), time_to_resolve: minutes(64, 2, 1, 1) });
  expect(fact("Contacted within 30 minutes", m)?.base).toBe("3 of 6 that are old enough to measure. 2 late. 1 not contacted. 1 of these fell into the quiet hours. 4 too new to measure.");
  expect(fact("Median time to resolve", m)?.value).toBe("1 h 04");
  expect(fact("Median time to resolve", m)?.base).toContain("1 left out: no time was recorded. 1 left out: the times cannot be right.");
  const none = metrics({ time_to_resolve: minutes(null, 0, 2) });
  expect(fact("Median time to resolve", none)).toMatchObject({ value: "N/A", base: "2 left out: no time was recorded." });
});

it("answers in the headline, also when there is nothing to answer", () => {
  expect(headline(metrics())).toBe("15 of 48 parcels rescued.");
  expect(headline(nothing)).toBe("No failed deliveries in these days.");
  expect(headline(metrics({ shipments: unknown("") }))).toBe("The number of parcels is unknown.");
});

it("says which source it shows and never passes a mix off as one", () => {
  expect(sourceText(["demo"])).toBe("Sample parcels. No real customer is counted here.");
  expect(sourceText(["pilot"])).toMatch(/^Live parcels\./);
  expect(sourceText(["pilot", "eval"])).toBe("Counted together: live parcels and judge tests. This is not a result of live work.");
  expect(sourceText([])).toMatch(/do not know/);
});

it("draws a bill for each parcel, and says how many it does not draw", () => {
  const bill = { case_id: "a", awb: "AWB0001", reason: "COD_NOT_READY", brand: "Neem & Co", city: null, proof: PROOFS.proven };
  const html = renderToStaticMarkup(
    <Router ssrPath="/results">
      <Tally all={241} places={[{ key: "rearranged", count: 240, parcels: [bill] }, { key: "none", count: 1, parcels: [{ ...bill, case_id: "b", proof: PROOFS.nothing }] }]} />
    </Router>,
  );
  expect(html).toContain("Rescued, delivery not confirmed yet");
  expect(html).toContain('href="/desk/a"');
  expect(html.match(/and \d+ more/g)).toEqual(["and 239 more"]);
  expect(html).toContain("<span class=\"sr\"> of 241</span>");
});

it("names the groups of both tables, and keeps N/A where nobody was contacted", () => {
  const group = { key: "COD_NOT_READY", shipments: 1, contacted: share(0, 1), replied: share(0, 0), rescued: share(0, 0) };
  expect(linesOf([group], reasonLine)).toEqual([{ key: "COD_NOT_READY", name: "Cash not ready", parcels: 1, replied: "N/A", rescued: "N/A" }]);
  expect(reasonLine("SOMETHING_NEW")).toBe("Another reason");
  expect(languageLine("unknown")).toBe("Not known yet");
  expect(languageLine("hi-Latn")).toBe("Hinglish");
});

it("counts days back from today in India", () => {
  expect(daysOf("7", "2026-12-25")).toEqual(["2026-12-19", "2026-12-25"]);
  expect(daysOf("1", "2026-12-25")).toEqual(["2026-12-25", "2026-12-25"]);
  expect(daysOf("30", "2027-01-05")).toEqual(["2026-12-07", "2027-01-05"]);
  expect(daysText("2026-12-19", "2026-12-25")).toBe("Sat 19 Dec to Fri 25 Dec");
});

it("says so while old numbers are on the screen", () => {
  const shown: MetricsReply = { from_day: "2026-12-19", to_day: "2026-12-25", timezone: "Asia/Kolkata", sources: ["demo"], generated_at: "2026-12-25T14:32:00+05:30", metrics: metrics(), places: [] };
  const asked: [string, string] = ["2026-12-19", "2026-12-25"];
  expect(stateText(shown, asked, null, false)).toBe("");
  expect(stateText(shown, ["2026-12-25", "2026-12-25"], null, false)).toMatch(/^Counting the other days\. These are the numbers for Sat 19 Dec to Fri 25 Dec, counted at 14:32\.$/);
  expect(stateText(shown, asked, null, true)).toMatch(/could not be read again/);
  expect(stateText(shown, asked, new ApiFailure(422, "range_too_big", "Please choose a shorter range."), false)).toMatch(/^Please choose a shorter range\. These/);
});

it("writes a real table, with the reason beside a number we do not have", () => {
  const html = renderToStaticMarkup(<Measures facts={factsOf(metrics())} />);
  expect(html).toContain("<caption>All measures</caption>");
  expect(html.match(/scope="row"/g)).toHaveLength(10);
  expect(html).toContain("The courier has not reported a delivery to us.");
});

it("shows the cost of a rescue with the server's own words", () => {
  const cost = (value: number | null) =>
    fact("Cost for each rescue", metrics({ cost: metric({ value, numerator: 8, denominator: 20, unit: "INR", note: "An estimate." }) }));
  expect(cost(0.77625)).toEqual({ name: "Cost for each rescue", value: "₹0.78", base: "An estimate." });
  expect(cost(0.001)?.value).toBe("Under ₹0.01");
  expect(cost(0)?.value).toBe("₹0.00");
  expect(cost(null)?.value).toBe("N/A");
});

it("says what each time is, and calls the first message by a name that people know", () => {
  const names = factsOf(metrics()).map((each) => each.name);
  expect(names.filter((each) => each.startsWith("Median time"))).toEqual(["Median time to resolve", "Median time from first contact", "Median time to proven change"]);
  const cost = unknown("We do not know the price of an opener and the price of a reply.");
  expect(fact("Cost for each rescue", metrics({ cost }))?.base).toBe("We do not know the price of a first outreach message and the price of a reply.");
});
