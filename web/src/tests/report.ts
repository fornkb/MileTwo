/* The stored test report as tables. Nothing is added: what a run does not hold is "Not run". */

import type { TestReport, TestRun } from "../api/types";
import { indiaDay } from "../desk/words";
import { clockText, dayText, languageName, upper } from "../shared/words";

export type Report = NonNullable<TestReport["report"]>;
export type Line = { name: string; chats: string; rules: string; ai: string };
type Score = { total: number; passed: number } | undefined;

const OUTCOMES: Record<string, string> = {
  reattempt: "New time",
  address: "Address",
  payment_mode: "Online payment",
  rto: "Return",
  opt_out: "Opt-out",
};
export const outcomeName = (code: string): string => OUTCOMES[code] ?? upper(code.replace(/_/g, " "));

/** The two runs may hold different chats. Then each score names its own number of them. */
function line(name: string, rules: Score, ai: Score): Line {
  const same = rules === undefined || ai === undefined || rules.total === ai.total;
  const right = (score: Score): string => {
    if (score === undefined) return "Not run";
    if (score.total === 0) return "N/A";
    return same ? `${score.passed} right` : `${score.passed} of ${score.total} right`;
  };
  return { name, chats: same ? String((rules ?? ai)?.total ?? "Unknown") : "Not the same", rules: right(rules), ai: right(ai) };
}

export function linesOf(report: Report, by: "by_language" | "by_outcome"): Line[] {
  const { rules, ai } = report;
  const nameOf = by === "by_language" ? languageName : outcomeName;
  const find = (run: TestRun | null, name: string): Score => run?.[by].find((group) => group.name === name);
  const names = new Set([...(rules?.[by] ?? []), ...(ai?.[by] ?? [])].map((group) => group.name));
  return [
    ...[...names].map((name) => line(nameOf(name), find(rules, name), find(ai, name))),
    line("All chats", rules ?? undefined, ai ?? undefined),
  ];
}

const SOURCES: Record<Report["source"], string> = {
  synthetic: "Chats that we made up for testing. No parcel is counted here.",
  eval: "Judge tests. No parcel of the desk is counted here.",
};
export const reportText = (report: Report): string =>
  `Run on ${dayText(indiaDay(report.generated_at))} at ${clockText(report.generated_at)}, version ${report.revision}. ${SOURCES[report.source]}`;
