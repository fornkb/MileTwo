import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Router } from "wouter";
import { ApiFailure } from "../api/client";
import { Bill } from "../shared/bill/Bill";
import { joins } from "../shared/bill/proof";
import { createPlayer } from "./player";
import { AWB, PROVEN, WHAT_IF } from "./samples";
import { Paper } from "./Scene";
import { NoStamp, StartPage } from "./StartPage";
import { SCENE_END, sceneAt } from "./timing";
import { failureText } from "./wayIn";

const words = (html: string): string =>
  html
    .replace(/<[^>]+>/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/\s+/g, " ")
    .trim();
const copyOf = (html: string, party: string): string =>
  words(html.match(new RegExp(`<section[^>]*data-copy="${party}".*?</section>`, "s"))?.[0] ?? "");
const TIMES = Array.from({ length: SCENE_END * 20 + 1 }, (_, n) => n / 20);

describe("the opening scene", () => {
  it("never shows the stamp before the whole record of the courier", () => {
    expect(TIMES.at(-1)).toBe(SCENE_END);
    for (const t of TIMES) {
      const { stamp, recordDate, recordSlot, emptyLines } = sceneAt(t);
      if (stamp.ink > 0) expect([t, recordDate, recordSlot, emptyLines]).toEqual([t, 1, 1, 0]);
    }
  });

  it("tells agree, book, check in this order", () => {
    const starts = (seen: (look: ReturnType<typeof sceneAt>) => number): number =>
      TIMES.find((t) => seen(sceneAt(t)) > 0) ?? Infinity;
    const order = [
      starts((look) => look.message.shown),
      starts((look) => look.struck),
      starts((look) => look.date),
      starts((look) => look.signed),
      starts((look) => look.sentOnce),
      starts((look) => look.recordDate),
      starts((look) => look.stamp.ink),
    ];
    expect(order).toEqual([...order].sort((a, b) => a - b));
    expect(new Set(order).size).toBe(order.length);
  });

  it("joins the copies only after the stamp", () => {
    for (const t of TIMES) {
      const { white, stamp } = sceneAt(t);
      if (white.aside === -1 && white.gap > -25) expect([t, stamp.ink]).toEqual([t, 1]);
    }
  });

  it("ends as the proven bill, with everything written and joined", () => {
    const end = sceneAt(SCENE_END);
    expect(end).toMatchObject({
      camera: { scale: 1, y: 0, pitch: 24, roll: expect.closeTo(-3.2) },
      landed: 1,
      struck: 1,
      date: 1,
      slot: 1,
      signed: 1,
      theirWords: 1,
      sentOnce: 1,
      emptyLines: 0,
      recordDate: 1,
      recordSlot: 1,
      stamp: { ink: 1, scale: 1 },
      push: 1,
      shake: 0,
    });
    expect(end.white.aside).toBe(-1);
    expect(end.pink.aside).toBe(1);
    expect(Math.abs(end.white.gap) + Math.abs(end.pink.gap)).toBeCloseTo(0);
    expect(end.pen.shown).toBe(0);
    expect(end.message.gone).toBe(1);
    expect(joins(PROVEN)).toEqual([true, true]);

    const scene = renderToStaticMarkup(<Paper />);
    const bill = renderToStaticMarkup(<Bill proof={PROVEN} awb={AWB} />);
    expect(copyOf(scene, "u")).toBe(copyOf(bill, "u"));
    expect(copyOf(scene, "t")).toBe(copyOf(bill, "t"));
    expect(copyOf(scene, "t")).toContain("CHECKED 14:28");
    // Here the yes is drawn as a line, and on the bill it is a word.
    expect(copyOf(scene, "c")).toBe(copyOf(bill, "c").replace("Changed from ", "").replace("haan ", ""));
  });
});

describe("playing it", () => {
  function stage() {
    const drawn: number[] = [];
    const queue = new Map<number, (now: number) => void>();
    let id = 0;
    let now = 0;
    const player = createPlayer(
      (t) => {
        drawn.push(t);
        return false;
      },
      { request: (draw) => (queue.set(++id, draw), id), cancel: (old) => void queue.delete(old) },
    );
    const run = (seconds: number): void => {
      for (let n = 0; n < seconds * 50; n++) {
        now += 20;
        const due = [...queue.values()];
        queue.clear();
        for (const draw of due) draw(now);
      }
    };
    return { player, drawn, queue, run, wait: (ms: number) => void (now += ms) };
  }

  it("plays once and then draws nothing more", () => {
    const { player, drawn, queue, run } = stage();
    player.play(false);
    run(SCENE_END + 1);
    expect(drawn[0]).toBe(0);
    expect(drawn.at(-1)).toBe(SCENE_END);
    expect(drawn).toEqual([...drawn].sort((a, b) => a - b));
    expect(queue.size).toBe(0);
  });

  it("shows only the finished picture to somebody who wants calm", () => {
    const { player, drawn, queue } = stage();
    player.play(true);
    expect(drawn).toEqual([SCENE_END]);
    expect(queue.size).toBe(0);
  });

  it("stands still while nobody can see it, and goes on from there", () => {
    const { player, drawn, queue, run, wait } = stage();
    player.play(false);
    run(2);
    const before = drawn.at(-1) ?? 0;
    player.seen(false);
    expect(queue.size).toBe(0);
    wait(60_000);
    player.seen(true);
    run(0.04);
    expect(drawn.at(-1)).toBeCloseTo(before + 0.02);
  });

  it("does not jump over a part when one picture is late", () => {
    const { player, drawn, run, wait } = stage();
    player.play(false);
    run(5);
    const before = drawn.at(-1) ?? 0;
    wait(3_000);
    run(0.02);
    expect(drawn.at(-1)).toBeCloseTo(before + 0.1);
  });
});

describe("the words", () => {
  const page = (): string =>
    words(
      renderToStaticMarkup(
        <QueryClientProvider client={new QueryClient()}>
          <Router ssrPath="/">
            <StartPage />
          </Router>
        </QueryClientProvider>,
      ),
    );

  it("has the approved sentences", () => {
    const text = page();
    for (const each of [
      "Missed delivery? Rebook it in one chat.",
      "The customer picks a time. We book it with the courier. Then we check the courier’s own record.",
      "Try it as the customer",
      "No sign-up needed.",
      "Operator desk",
      "Signed by the customer. Sent by us. Stamped when the courier has it.",
      "Play again",
      "No stamp, no promise.",
      "Be the customer",
      "Start the chat",
      "Run the desk",
      "Open the desk",
      "All parcels here are samples. Please don’t type real phone numbers or addresses.",
    ]) {
      expect(text).toContain(each);
    }
  });

  it("has no word of the trade, no demo tag and no phone number", () => {
    const messages = [
      new ApiFailure(0, "offline", "x"),
      new ApiFailure(429, "demo_full", "Many demos are open", 600),
      new ApiFailure(503, "demo_unavailable", "The demo is not set up here."),
      new ApiFailure(503, "try_again", "x", 60),
      new Error("x"),
    ].map(failureText);
    const all = [page(), ...messages].join(" ");
    expect(all).not.toMatch(/\bTMS\b|\bNDR\b|AI agent|\bdemos?\b/i);
    expect(all.replace(/AWB\s*\d+\s*\d+/g, "")).not.toMatch(/\d{10}/);
  });

  it("puts the stamp only where the courier's record shows the choice", () => {
    for (const each of WHAT_IF) {
      const html = renderToStaticMarkup(<NoStamp first={each.key} />);
      const stamped = each.proof.courier.state === "shows";
      expect(html.includes("CHECKED")).toBe(stamped);
      expect(html.includes("Done. Your delivery is scheduled")).toBe(stamped);
      expect(words(html)).toContain(each.desk);
    }
  });
});

describe("when the way in is closed", () => {
  it("says what happened and when to come back", () => {
    expect(failureText(new ApiFailure(0, "offline", ""))).toContain("Check your connection");
    expect(failureText(new ApiFailure(429, "demo_full", "", 600))).toContain("Too many people");
    expect(failureText(new ApiFailure(429, "demo_full", "", 600))).toContain("in 10 minutes");
    expect(failureText(new ApiFailure(429, "demo_full", "", 40))).toContain("in a minute");
    expect(failureText(new ApiFailure(503, "try_again", "", null))).toContain("in a few minutes");
    expect(failureText(new ApiFailure(500, "error", ""))).toContain("try again");
  });
});
