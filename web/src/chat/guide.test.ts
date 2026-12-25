import { describe, expect, it } from "vitest";
import type { Chat, Proof, QueueRow, TimelineEntry } from "../api/types";
import { caseView, chat, PROOFS, row, SAT } from "../test/fixtures";
import { guide, momentOf, type Asked } from "./guide";
import { sayings } from "./sayings";
import { aiLine, story } from "./story";

const offer = { id: "o", value: SAT, seq: 1, shown: [] };
const moment = (shown: Partial<Chat>, mine: Partial<QueueRow> = {}, asked: Asked | null = null) => ({
  chat: chat(shown),
  row: row(mine),
  asked,
  day: asked === "time" ? "2026-12-26" : null,
});
const title = (...given: Parameters<typeof moment>) => guide(moment(...given)).title;
const person = { answered_by: "person" } as const;

describe("the headline", () => {
  it.each<[string, Parameters<typeof moment>, string]>([
    ["asked", [{ proof: PROOFS.asked, offer }], "Say yes to Sat 26 Dec, evening."],
    ["ready", [{ proof: PROOFS.ready, ...person }], "You said yes. The operator books it."],
    ["sending", [{ proof: PROOFS.sending, status: "confirming" }], "Booking it with the courier."],
    ["delayed", [{ proof: PROOFS.delayed, status: "confirming" }], "No clear answer from the courier."],
    ["doubt", [{ proof: PROOFS.doubt, ...person }], "We could not prove it."],
    ["differs", [{ proof: PROOFS.differs, ...person }], "The courier has a different time."],
    ["proven", [{ proof: PROOFS.proven, status: "done" }], "Booked, and the courier has it."],
    ["stopped", [{ proof: PROOFS.stopped, opted_out: true, status: "opted_out" }], "You will not hear from us again."],
    ["handed over", [{ handed_over: true }], "A person takes over from here."],
    ["paused", [person], "A person takes over from here."],
    ["taken over", [person, { owner: "human" }], "A person is answering you now."],
    ["an operator's offer", [{ ...person, offer, proof: PROOFS.asked }, { owner: "human" }], "An operator made you an offer."],
    ["a missing time", [{}, {}, "time"], "What time on Sat 26 Dec?"],
    ["a missing house", [{}, {}, "house"], "Type the missing part of the address."],
  ])("fits the moment: %s", (_, given, wanted) => {
    expect(title(...given)).toBe(wanted);
  });

  it("offers nothing to say while the automation waits for a person", () => {
    expect(sayings(moment({ handed_over: true }))).toEqual([]);
    expect(sayings(moment({}))).not.toEqual([]);
  });

  it("says booked only when the courier's record shows it", () => {
    for (const [name, proof] of Object.entries(PROOFS) as [string, Proof][]) {
      for (const status of ["open", "confirming", "done", "ended"] as const) {
        const said = title({ proof, status });
        if (proof.courier.state !== "shows") expect(said, `${name} ${status}`).not.toMatch(/^(Booked|Saved)/);
      }
    }
  });

  it("reminds of the day after an address alone", () => {
    const value = { action: "address", date: null, slot: null } as const;
    const proof = { ...PROOFS.proven, courier: { ...PROOFS.proven.courier, value } };
    expect(title({ proof, status: "done" }, { done_so_far: ["address"] })).toBe("Saved, and the courier has it.");
    expect(title({ proof, status: "done" }, { done_so_far: ["address", "reattempt"] })).toMatch(/^Booked/);
  });

  it("knows what our last message asked for", () => {
    const view = caseView();
    const ask = { ...view.messages[0]!, sender: "ai" as const, template: "ask_pincode" };
    expect(momentOf(chat(), row(), { ...view, messages: [ask] }).asked).toBe("pincode");
    expect(momentOf(chat(), row(), undefined).asked).toBeNull();
  });
});

describe("things to say", () => {
  const friday = Date.parse("2026-12-25T09:00:00Z");
  it("are three at most and none after STOP or while we book", () => {
    for (const reason of ["ADDRESS_ISSUE", "COD_NOT_READY", "CUSTOMER_REFUSED", "CUSTOMER_NOT_REACHABLE"]) {
      expect(sayings(moment({}, { reason }), friday).length).toBeLessThanOrEqual(3);
    }
    expect(sayings(moment({ status: "confirming" }))).toEqual([]);
    expect(sayings(moment({ opted_out: true }))).toEqual([]);
  });
  it("names the Sunday only when it is one", () => {
    const parso = (now: number) => sayings(moment({}, { reason: "CUSTOMER_NOT_REACHABLE" }), now)[1]?.[1];
    expect(parso(friday)).toBe("The day after tomorrow, a Sunday");
    expect(parso(friday + 24 * 3600 * 1000)).toBe("The day after tomorrow");
  });
});

describe("what happened", () => {
  const entry = (change: Partial<TimelineEntry>): TimelineEntry => ({
    at: "2026-12-25T14:21:00+05:30",
    kind: "note",
    title: "",
    detail: null,
    actor: "ai",
    status: null,
    attempt: null,
    key_fingerprint: null,
    ...change,
  });
  it("speaks to the visitor, not about them", () => {
    const view = caseView({
      timeline: [
        entry({ kind: "failed_attempt", title: "Delivery attempt 1 failed", detail: "ADDRESS_ISSUE", actor: "tms" }),
        entry({ kind: "message", title: "The customer wrote", detail: "[hidden]", actor: "customer" }),
        entry({ kind: "tms_attempt", title: "Sent to the courier: x", detail: "HTTP 500: a server error", status: "no_effect", attempt: 1 }),
        entry({ kind: "verification", title: "Verified with the courier", detail: "The courier shows it in its reply: new delivery.", status: "succeeded" }),
        entry({ kind: "opt_out", title: "The customer said STOP", actor: "customer" }),
      ],
    });
    const mine = { ...chat().messages[0]!, sender: "customer" as const, text: "House 14", at: "2026-12-25T08:51:00Z" };
    expect(story(view, chat({ messages: [mine] })).map((line) => line.text)).toEqual([
      "Delivery attempt 1 failed: address problem",
      "You wrote “House 14”",
      "Try 1: HTTP 500: a server error",
      "The courier shows it in its reply: new delivery.",
      "You said STOP",
    ]);
  });
  it("says whether an AI was needed", () => {
    expect(aiLine(caseView())).toMatch(/^No AI was needed/);
    const read = (covered: boolean) => {
      const saw = { sent: true, text: "call [PHONE]", covered, providers: ["gemini"], note: "" };
      return aiLine(caseView({ messages: caseView().messages.map((each) => ({ ...each, ai_saw: saw })) }));
    };
    expect(read(false)).toMatch(/with private details hidden: “call \[PHONE\]”$/);
    expect(read(true)).toContain("and it saw the words that we cover here");
  });
});
