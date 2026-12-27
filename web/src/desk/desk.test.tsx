/* The desk without a browser: what it decides, what it says, and what it draws. */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Router } from "wouter";
import type { CaseView, Offer, QueueRow, Sync, TimelineEntry, Write } from "../api/types";
import { at, caseView, PROOFS, ROWS, row } from "../test/fixtures";
import { Act } from "./Act";
import { steady } from "./Browse";
import { asText, explain } from "./chain";
import { dayChoices, stillOpen } from "./days";
import { changeDraft, draftOf, keepDraftsOf, sent } from "./drafts";
import { awbPart, clearView, readView, toFilters, writeView } from "./filters";
import { Row } from "./Row";
import { Side } from "./Side";
import { nextStep, type Step } from "./step";
import { stream } from "./stream";
import { syncWords } from "./SyncLine";
import { Talk } from "./Talk";
import { whyHere } from "../shared/words";
import { findingWords, KNOWN_CODES, readWords, refusal } from "./words";

const ME = "agent-one";
const html = (page: ReactNode): string =>
  renderToStaticMarkup(
    <Router ssrPath="/desk">
      <QueryClientProvider client={new QueryClient()}>{page}</QueryClientProvider>
    </Router>,
  );
const plain = (markup: string): string => markup.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();

const base = caseView();
const chat = base.chat!;
const mine = { ...chat, owner: "human" as const, operator: ME };
const write = (change: Partial<Write> = {}): Write => ({
  id: "w1",
  action: "reattempt",
  change: { summary: "new delivery", date: "2026-12-28", slot: "morning", note: null, payment_mode: null, changed_fields: null },
  state: "SUCCEEDED",
  actor: "customer",
  tries: 2,
  http_status: 200,
  failure: null,
  key_fingerprint: "…5da91f",
  created_at: at("14:31"),
  verified_at: at("14:32"),
  why: "",
  verified: null,
  proven_by: "answer",
  uncertain: null,
  can_verify: false,
  ...change,
});
const entry = (kind: TimelineEntry["kind"], change: Partial<TimelineEntry> = {}): TimelineEntry =>
  ({ at: at("14:31"), kind, title: "", detail: null, actor: "worker", status: null, attempt: null, key_fingerprint: null, ...change }) as TimelineEntry;
const offer = { id: "o1", action: "reattempt", change: write().change, can_confirm: true } as unknown as Offer;

describe("the next step", () => {
  const cases: [string, Partial<CaseView>, Step][] = [
    ["a stopped customer", { opt_out: { at: at("14:31"), origin: "customer", another_parcel: false, tms_sync: "synced" } }, { kind: "stopped" }],
    ["no chat yet", { chat: null }, { kind: "not_started" }],
    ["no right to change", { can_change: false }, { kind: "read_only" }],
    ["an old chat", { can_write: false }, { kind: "replaced" }],
    ["a case with a suggestion", {}, { kind: "take", why: "suggested" }],
    ["a running chat", { handover: { ...base.handover, needs_person: false } }, { kind: "take", why: "automatic" }],
    ["a change in doubt", { writes: [write({ state: "UNCERTAIN", can_verify: true })] }, { kind: "take", why: "doubt" }],
    ["another recipient", { can_write: false, chat: { ...chat, check_recipient: true } }, { kind: "take", why: "recipient" }],
    ["another recipient, taken over", { can_write: false, chat: { ...mine, check_recipient: true }, offer }, { kind: "recipient" }],
    ["somebody else's chat", { chat: { ...mine, operator: "agent-two" }, offer }, { kind: "other", name: "agent-two" }],
    ["my chat", { chat: mine }, { kind: "write", settled: false }],
    ["my chat with a yes", { chat: mine, offer }, { kind: "book", offer }],
    ["my chat with an offer but no yes", { chat: mine, offer: { ...offer, can_confirm: false } }, { kind: "write", settled: false }],
    ["my chat while it is booked", { chat: { ...mine, state: "WRITING" }, offer }, { kind: "booking" }],
    ["my chat after the booking", { chat: mine, writes: [write()] }, { kind: "write", settled: true }],
  ];
  it.each(cases)("of %s", (_, change, step) => {
    expect(nextStep(caseView(change), ME)).toEqual(step);
  });

  const bar = (change: Partial<CaseView>): string =>
    plain(html(<Act view={caseView(change)} me={ME} checking={false} setChecking={() => undefined} onSent={() => undefined} />));
  it("is the only thing on offer", () => {
    expect(bar({ can_write: false, chat: { ...mine, check_recipient: true }, offer })).toBe(
      "Is this the right person? Until you confirm, nothing is sent or booked. Confirm the recipient",
    );
    expect(bar({ chat: mine, offer })).toBe("They said yes. Nothing is booked until you do it. Book Mon 28 Dec, morning");
    const link = { ...offer, action: "payment_mode", change: { ...offer.change, date: null, slot: null } } as Offer;
    expect(bar({ chat: mine, offer: link })).toMatch(/Book online payment$/);
    expect(bar({ chat: { ...mine, state: "WRITING" } })).toBe("Being booked. Wait for the result before you offer something else.");
    expect(bar({ writes: [write({ state: "UNCERTAIN", can_verify: true })] })).toContain("Check the courier again");
    expect(bar({ chat: mine, writes: [write()] })).not.toContain("New time");
    expect(bar({ chat: mine })).toMatch(/Message New time Address Online payment Return Give back/);
  });
  it("shows a suggested time as a question, not as something done", () => {
    const handover = { ...base.handover, day: "2026-12-26", slot: "evening" as const, suggested_reply: { ...base.handover.suggested_reply!, as_offer: true } };
    expect(bar({ handover })).toBe("Suggested: offer Sat 26 Dec, evening. Take over");
  });
});

describe("a draft", () => {
  it("keeps its mark for every retry and gets a new one after success", () => {
    changeDraft("a", { message: "hello" });
    const first = draftOf("a").ids.write;
    changeDraft("a", { message: "hello there" });
    expect(draftOf("a").ids.write).toBe(first);
    sent("a", "write", "hello there");
    expect(draftOf("a").message).toBe("");
    expect(draftOf("a").ids.write).not.toBe(first);
    expect(draftOf("b").message).toBe("");
  });
  it("keeps what was typed after the message went off", () => {
    changeDraft("c", { message: "one two" });
    sent("c", "write", "one");
    expect(draftOf("c").message).toBe("one two");
  });
  it("ends with the session, because it can hold an address", () => {
    keepDraftsOf("one");
    changeDraft("d", { address: { line1: "made up 1", landmark: "", city: "", pincode: "" } });
    keepDraftsOf("one");
    expect(draftOf("d").address?.line1).toBe("made up 1");
    keepDraftsOf("two");
    expect(draftOf("d").address).toBeNull();
  });
  it("stays in the box when somebody else has the chat now", () => {
    const id = "99999999-0000-4000-8000-000000000000";
    changeDraft(id, { message: "my long answer", refused: { where: "write", doing: "say", failure: { code: "not_owner", status: 409, message: "" } } });
    const view = caseView({ case_id: id, chat: { ...mine, operator: "agent-two" } });
    const bar = html(<Act view={view} me={ME} checking={false} setChecking={() => undefined} onSent={() => undefined} />);
    expect(bar).toContain(">my long answer</textarea>");
    expect(bar).toMatch(/<button class="primary" disabled="">Send/);
    expect(plain(bar)).toContain("Too late. agent-two answers this chat now. Your click changed nothing.");
  });
});

describe("a refusal", () => {
  const say = (code: string, doing: Parameters<typeof refusal>[1] = "offer", status = 409): string => {
    const { lead, text } = refusal({ code, status, message: "The courier said no." }, doing, "agent-two");
    return `${lead} ${text}`;
  };
  it.each(KNOWN_CODES)("%s has its own words", (code) => {
    expect(say(code)).not.toMatch(/_|undefined/);
    expect(say(code)).not.toContain("said no");
  });
  it("says who was faster", () => {
    expect(say("already_taken", "take")).toBe("Too late. agent-two took over a moment before you. Your click changed nothing.");
  });
  it("does not call an unknown result a failure", () => {
    expect(say("", "offer", 0)).toBe("No answer. We do not know if it arrived. Please try again. It can never arrive twice.");
  });
  it("shows the server's sentence for a code it does not know", () => {
    expect(say("something_new", "book")).toBe("Not booked. The courier said no.");
  });
});

it("tells the feed of parcels from the record of one parcel", () => {
  const never: Sync = { job_id: null, state: "never", done: 0, total: null, failed: 0, requested_at: null, last_success_at: null, cooldown_seconds: null, retryable: false };
  expect(syncWords(never)).toBe("Feed not synced yet");
  expect(syncWords({ ...never, last_success_at: "2026-12-25T14:20:00+05:30" })).toBe("Courier read at 14:20");
});

it("says what a check found and what a message meant", () => {
  expect(findingWords("unchanged", "reattempt")).toContain("does not prove");
  expect(readWords("The customer wants: new delivery on Mon 28 Dec, morning.")).toBe("Wants a new delivery on Mon 28 Dec, morning.");
});

it("never says TMS or NDR in a text of ours", () => {
  const files = import.meta.glob<string>("./*.{ts,tsx}", { query: "?raw", import: "default", eager: true });
  const ours = Object.entries(files).filter(([name]) => !name.includes(".test."));
  expect(ours.length).toBeGreaterThan(10);
  for (const [name, source] of ours) expect(source, name).not.toMatch(/\b(TMS|NDR)s?\b/);
});

describe("the days of a new offer", () => {
  const days = (moment: string) => dayChoices(Date.parse(moment)).map((day) => `${day.date} ${day.open.length}`);
  it("change at midnight in India, not in London", () => {
    expect(days("2026-12-25T23:59:00+05:30")).toEqual(["2026-12-25 0", "2026-12-26 3", "2026-12-27 0", "2026-12-28 3"]);
    expect(days("2026-12-26T00:01:00+05:30")).toEqual(["2026-12-26 3", "2026-12-27 0", "2026-12-28 3", "2026-12-29 3"]);
  });
  it("leave out what is over today", () => {
    expect(days("2026-12-25T11:59:00+05:30")[0]).toBe("2026-12-25 3");
    expect(days("2026-12-25T12:00:00+05:30")[0]).toBe("2026-12-25 2");
    expect(days("2026-12-25T16:00:00+05:30")[0]).toBe("2026-12-25 1");
  });
  it("never offer a Sunday", () => {
    const [sunday] = dayChoices(Date.parse("2026-12-27T09:00:00+05:30"));
    expect(sunday).toEqual({ date: "2026-12-27", sunday: true, open: [] });
  });
  it("drop a choice that ended while the form was open", () => {
    const later = dayChoices(Date.parse("2026-12-25T16:00:00+05:30"));
    expect(stillOpen({ date: "2026-12-25", slot: "afternoon" }, later)).toEqual({ date: "2026-12-25", slot: null });
    expect(stillOpen({ date: "2026-12-26", slot: "afternoon" }, later)).toEqual({ date: "2026-12-26", slot: "afternoon" });
  });
});

describe("the list", () => {
  it.each(ROWS.map((each) => [each.awb, each] as [string, QueueRow]))("draws %s", (awb, each) => {
    const markup = html(<Row row={each} me={ME} readAt={0} search="tab=all" />);
    expect(markup).toContain(`href="/desk/${each.case_id}?tab=all"`);
    expect(plain(markup)).toContain(awb.slice(-4));
    expect(plain(markup)).not.toMatch(/TMS|NDR|_|undefined|null/);
  });
  it("does not move under the cursor", () => {
    const [a, b, c, d] = ["a", "b", "c", "d"].map((case_id) => row({ case_id }));
    const fresh = row({ case_id: "b", attempt: 2 });
    expect(steady([a!, b!, c!], [d!, c!, fresh])).toEqual([a, fresh, c, d]);
  });
  it("keeps its filters in the address", () => {
    const view = readView("tab=active&q=0462&flag=second&owner=me&lang=hi&city=Pune");
    expect(readView(writeView(view))).toEqual(view);
    expect(toFilters(view)).toMatchObject({ awb: "0462", second_attempt: true, owner: "me", language: "hi", city: "Pune" });
    expect(writeView(clearView(view))).toBe("tab=active");
    expect(readView("tab=nonsense").tab).toBe("needs_human");
    const waiting = { ...readView("", "all"), tab: "needs_human" as const };
    expect(readView("", "all").tab).toBe("all"); // a visitor sees all five parcels first
    expect(readView(writeView(waiting, "all"), "all")).toEqual(waiting);
    expect(awbPart(" 77 88 ")).toBe("7788");
  });
});

describe("a case on the screen", () => {
  const timeline = base.messages.map((message) =>
    entry("message", { at: message.at, detail: message.text, actor: message.sender }),
  );
  it("covers hidden words with bars, never with brackets", () => {
    const view = caseView({ timeline, shipment: { ...base.shipment, remark: "[hidden] was not there" } });
    for (const markup of [
      html(<Talk view={view} me={ME} english />),
      html(<Side view={view} own={false} shows="facts" show={() => undefined} />),
    ]) {
      expect(markup).not.toContain("[hidden]");
      expect(markup).toContain("hidden");
    }
  });
  it("shows our messages in English, and the customer's words as they are", () => {
    const [english, own] = [true, false].map((on) => html(<Talk view={{ ...base, timeline }} me={ME} english={on} />));
    expect(english).toContain("You asked us to deliver");
    expect(own).toContain("आपने Tulsi Home");
    expect(english).toContain('<p lang="hi">');
    expect(english).toContain("से बात कराओ");
  });
});

it("does not say that a person wrote the automatic result", () => {
  const done = { ...base.messages[0]!, sender: "operator" as const, kind: "outcome" as const, text: "Done." };
  const timeline = [entry("message", { detail: "Done.", actor: `operator:${ME}` })];
  const [item] = stream(caseView({ messages: [done], timeline }), ME);
  expect(item).toMatchObject({ kind: "ours", cap: "Result told to the customer", person: false });
});

it("calls it a result only when there is one", () => {
  const unclear = { ...base.messages[0]!, kind: "outcome" as const, template: "needs_human", text: "We are checking it." };
  const [item] = stream(caseView({ messages: [unclear], timeline: [entry("message", { detail: unclear.text })] }), ME);
  expect(item).toMatchObject({ kind: "ours", cap: null });
});

it("says in three words that a person was asked", () => {
  const asked = { ...base.messages[0]!, sender: "customer" as const, kind: "inbound" as const, text: "call me" };
  const timeline = [
    entry("message", { detail: "call me", actor: "customer" }),
    entry("understood", { detail: "The customer asked for a person.", status: "handed_over", actor: "rules" }),
  ];
  const [item] = stream(caseView({ messages: [asked], timeline }), ME);
  expect(item).toMatchObject({ kind: "theirs", reading: { text: "Handed to a person" } });
});

describe("how did this happen", () => {
  const said = (seq: number, sender: "ai" | "customer", text: string, time: string) => ({ ...base.messages[0]!, seq, sender, text, english: null, at: at(time) });
  const told = (text: string, time: string, change: Partial<TimelineEntry> = {}) => entry("message", { detail: text, at: at(time), ...change });
  const key = "…5da91f";
  // The same wish twice, with another one between. The yes belongs to the second.
  const view = caseView({
    proof: PROOFS.proven,
    writes: [write()],
    offers: [{ by_person: false, ended_why: "The customer chose another time." }, { by_person: false, ended_why: null }] as unknown as CaseView["offers"],
    messages: [said(1, "customer", "monday", "14:20"), said(2, "ai", "Mon 28 Dec?", "14:21"), said(3, "customer", "monday", "14:25"), said(4, "ai", "Mon 28 Dec?", "14:26"), said(5, "customer", "yes", "14:31")],
    timeline: [
      told("monday", "14:20", { actor: "customer" }),
      told("Mon 28 Dec?", "14:21", { kind: "proposal" }),
      told("monday", "14:25", { actor: "customer" }),
      told("Mon 28 Dec?", "14:26", { kind: "proposal" }),
      told("yes", "14:31", { actor: "customer" }),
      entry("confirmation", { status: "confirmed", actor: "customer", key_fingerprint: key }),
      entry("tms_attempt", { attempt: 1, status: "no_effect", detail: "the courier answered with an error", key_fingerprint: key }),
      entry("tms_attempt", { attempt: 2, status: "accepted", key_fingerprint: key }),
      entry("verification", { status: "succeeded", key_fingerprint: key, at: at("14:32") }),
    ],
  });
  it("tells each step once, in order", () => {
    const { title, links } = explain(view);
    expect(title).toBe("Why the courier has Mon 28 Dec, morning");
    expect(links.map((link) => `${link.at.slice(11, 16)} ${link.text}`)).toEqual([
      "14:20 The customer wrote “monday”",
      "14:21 We offered exactly this: Mon 28 Dec? The customer chose another time.",
      "14:25 The customer wrote “monday”",
      "14:26 We offered exactly this: Mon 28 Dec?",
      "14:31 The customer said yes: “yes”",
      "14:31 Try 1: The courier answered with an error",
      "14:31 Try 2: Accepted",
      "14:32 The courier’s answer shows: Mon 28 Dec, morning",
    ]);
    const theirs = stream(view, ME).filter((item) => item.kind === "theirs");
    expect(theirs.map((item) => item.message.seq)).toEqual([1, 3, 5]);
  });
  it("only claims a look at the record when there was one", () => {
    expect(explain(view).short).toContain("its answer shows the same");
    const read = explain({ ...view, writes: [write({ proven_by: "read" })] });
    expect(read.short).toContain("its record says the same");
    expect(read.links.at(-1)!.text).toBe("The courier’s record says: Mon 28 Dec, morning");
  });
  it("names the try that the courier accepted, also when only the record proves it", () => {
    const read = { ...view, writes: [write({ proven_by: "read" })] };
    expect(explain(read).short).toContain("the courier accepted it on try 2, its record says the same");
    const courier = (shown: CaseView) => stream(shown, ME).find((item) => item.kind === "courier")?.text;
    expect(courier(read)).toBe("Courier accepted it on try 2, and its record agrees");
    expect(courier({ ...read, timeline: read.timeline.filter((each) => each.status !== "accepted") })).toBe("The courier’s record has it");
  });
  it("does not call a doubt proven", () => {
    const doubt = explain({ ...view, proof: PROOFS.doubt, writes: [write({ state: "UNCERTAIN", proven_by: null, can_verify: true })], timeline: view.timeline.slice(0, 7) });
    expect(doubt.title).toBe("Why this is not proven");
    expect(doubt.unknown).toContain("Check the record before a new try");
    expect(asText(view, explain(view))).toContain(base.shipment.awb);
  });
});

describe("what somebody else did meanwhile", () => {
  it("calls an offer mine only if I answer the chat", () => {
    const asked = row({ owner: "human", operator: "agent-two", tab: "needs_human", proof: PROOFS.asked });
    const mine = whyHere({ ...asked, operator: ME }, ME);
    expect(mine).toMatch(/your/i);
    expect(whyHere(asked, ME)).not.toMatch(/your/i);
  });
  it("keeps the place of a parcel that left the list, and says so", () => {
    const drawn = plain(html(<Row row={row()} me={ME} readAt={0} left />));
    expect(drawn).toContain("Not in this list any more.");
    expect(html(<Row row={row()} me={ME} readAt={0} left />)).toContain("data-row");
  });
  it("draws a change that it does not know", () => {
    const strange = { ...row(), proof: { ...PROOFS.proven, customer: { ...PROOFS.proven.customer, value: { action: "swap", date: null, slot: null } } } } as unknown as QueueRow;
    expect(plain(html(<Row row={strange} me={ME} readAt={0} />))).toContain("AWB");
  });
});
