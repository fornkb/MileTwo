import { expect, it } from "vitest";
import { PROOFS, row, ROWS } from "../test/fixtures";
import { clockText, dayText, waited, waitingNow, WHY, whyHere } from "./words";

it("writes days and times the way India reads them, wherever the browser is", () => {
  expect(dayText("2026-12-28")).toBe("Mon 28 Dec");
  expect(dayText("2027-09-01")).toBe("Wed 1 Sep");
  expect(clockText("2026-12-25T09:01:00Z")).toBe("14:31");
  expect(clockText(null)).toBe("");
});

it("lets the waiting time go on between two answers", () => {
  expect(waited(96 * 60)).toBe("1 h 36");
  expect(waited(20)).toBe("0 min");
  expect(waited(3600)).toBe("1 h 00");
  expect(waitingNow(row({ waiting_seconds: 60 }), 1_000, 31_000)).toBe(90);
  expect(waitingNow(row({ waiting_seconds: null }), 0, 9_000)).toBeNull();
});

it("gives each row one sentence", () => {
  expect(ROWS.map((each) => whyHere(each, "agent-one"))).toEqual([
    "Wants another time, but this one is already booked.",
    "We sent a change. The courier may or may not have it.",
    "Asks for a person.",
    "The courier has a different time than we sent.",
    "We could not understand the message.",
    "Offer sent. Waiting for a yes.",
    "New delivery booked. The courier has it.",
  ]);
});

it("tells the person at work what is next", () => {
  const mine = { owner: "human", operator: "agent-one", why_code: null } as const;
  expect(whyHere(row(mine), "agent-one")).toBe("You answer this chat.");
  expect(whyHere(row(mine), "agent-two")).toBe("agent-one answers this chat.");
  expect(whyHere(row({ ...mine, proof: PROOFS.asked }), "agent-one")).toBe(
    "Your offer waits for a yes.",
  );
  expect(whyHere(row({ ...mine, proof: PROOFS.ready }), "agent-one")).toBe(
    "Said yes to your offer. Book it now.",
  );
});

it("falls back to the server's sentence for a reason it does not know", () => {
  const strange = row({ why_code: "brand_new", why_here: "Something new happened." });
  expect(whyHere(strange, "x")).toBe("Something new happened.");
  expect(Object.values(WHY).every((words) => words.endsWith("."))).toBe(true);
});
