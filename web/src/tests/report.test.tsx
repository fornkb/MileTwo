import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import type { TestReport } from "../api/types";
import { linesOf, outcomeName, reportText, type Report as Stored } from "./report";
import { Report } from "./TestsPage";

const group = (name: string, total: number, passed: number) => ({ name, total, passed });
const stored = (change: Partial<Stored> = {}): Stored => ({
  generated_at: "2026-12-25T09:02:00Z",
  revision: "abc1234",
  source: "synthetic",
  rules: { total: 4, passed: 3, by_language: [group("en", 3, 2), group("ta", 1, 1)], by_outcome: [group("opt_out", 4, 3)] },
  ai: { total: 4, passed: 4, by_language: [group("en", 3, 3), group("ta", 1, 1)], by_outcome: [group("opt_out", 4, 4)] },
  ...change,
});
const show = (answer: Partial<TestReport>): string => renderToStaticMarkup(<Report answer={{ available: true, reason: null, report: null, ...answer }} />);

it("shows an honest empty page without a report, and no number", () => {
  const html = show({ available: false, reason: "No test report yet." });
  expect(html).toContain("No test report yet</h2>");
  expect(html).not.toContain("<table");
  expect(show({ available: false, reason: "The test report could not be read." })).toContain("could not be read</h2>");
});

it("shows exactly the stored scores, side by side", () => {
  expect(linesOf(stored(), "by_language")).toEqual([
    { name: "English", chats: "3", rules: "2 right", ai: "3 right" },
    { name: "Tamil", chats: "1", rules: "1 right", ai: "1 right" },
    { name: "All chats", chats: "4", rules: "3 right", ai: "4 right" },
  ]);
  expect(linesOf(stored(), "by_outcome")[0]?.name).toBe("Opt-out");
});

it("says when a run is missing or held other chats", () => {
  expect(linesOf(stored({ ai: null }), "by_language")[0]).toEqual({ name: "English", chats: "3", rules: "2 right", ai: "Not run" });
  const other = { total: 2, passed: 2, by_language: [group("en", 2, 2)], by_outcome: [] };
  expect(linesOf(stored({ ai: other }), "by_language")[0]).toEqual({ name: "English", chats: "Not the same", rules: "2 of 3 right", ai: "2 of 2 right" });
  const empty = { total: 0, passed: 0, by_language: [group("en", 0, 0)], by_outcome: [] };
  expect(linesOf(stored({ rules: empty, ai: null }), "by_language")[0]?.rules).toBe("N/A");
});

it("names the date, the version and the source", () => {
  expect(reportText(stored())).toBe("Run on Fri 25 Dec at 14:32, version abc1234. Chats that we made up for testing. No parcel is counted here.");
  expect(reportText(stored({ source: "eval" }))).toContain("Judge tests.");
  expect(outcomeName("needs_human")).toBe("Needs human");
});
