import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Chat, ChatMessage, Language } from "../api/types";
import { ApiFailure } from "../api/client";
import { chat, HINDI_OFFER, MON, stillChat } from "../test/fixtures";
import { Exact, Phone } from "./Phone";
import { langOf, PHONE } from "./phoneWords";
import { dayParts, places, split } from "./replies";

const LANGUAGES: Language[] = ["en", "hi-Latn", "hi", "ta"];
const draw = (shown: Chat, change = {}) =>
  renderToStaticMarkup(<Phone handle={stillChat(shown, change)} />);
const ours = (text: string, change: Partial<ChatMessage> = {}): ChatMessage => ({
  seq: 1,
  sender: "assistant",
  text,
  at: "2026-12-25T14:21:00+05:30",
  client_id: null,
  proven: null,
  shown: [],
  ...change,
});

describe("the exact day and time", () => {
  it.each([
    ["We'll schedule it for Sat 26 Dec, evening. Is that correct?", ["Sat 26 Dec", "evening"]],
    ["Mon 28 Dec, subah ko delivery rakh dein? Sahi hai?", ["Mon 28 Dec", "subah"]],
    ["सोम 28 दिसंबर, सुबह को डिलीवरी रखें? क्या यह सही है?", ["सोम 28 दिसंबर", "सुबह"]],
    ["திங்கள் 28 டிசம்பர், காலை டெலிவரி செய்யவா?", ["திங்கள் 28 டிசம்பர்", "காலை"]],
  ])("stand out in %s", (text, shown) => {
    const page = renderToStaticMarkup(<Exact text={text} shown={shown} />);
    for (const word of shown) expect(page).toContain(`<b>${word}</b>`);
    expect(page.match(/<b>/g)).toHaveLength(2);
    expect(page.replace(/<[^>]+>/g, "").replaceAll("&#x27;", "'")).toBe(text);
  });
  it("takes special signs as they are and ignores words that are not there", () => {
    expect(renderToStaticMarkup(<Exact text="a (b) c" shown={["(b)", "x", ""]} />)).toBe("a <b>(b)</b> c");
    const text = "Sat, evening? Or reply morning or evening.";
    expect(split(text, ["Sat", "evening"])).toEqual(["", "Sat", ", ", "evening", "? Or reply morning or evening."]);
  });
  it("are marked only in the message of the open offer", () => {
    expect(draw(HINDI_OFFER).match(/<b>(?!\d)/g)).toHaveLength(2);
    expect(draw({ ...HINDI_OFFER, offer: null })).not.toMatch(/<b>सो/);
  });
});

describe("quick replies", () => {
  const known = chat({
    quick_replies: [
      ...chat().quick_replies,
      { button: "evening", label: "Evening", kind: "slot", value: "evening" },
    ],
  });
  it.each([
    ["days", chat()],
    ["a known day", known],
    ["an offer", HINDI_OFFER],
  ])("all have a place: %s", (_, shown) => {
    const { answers, lead, rest } = places(shown);
    const names = [...answers, ...lead, ...rest].map((reply) => reply.button);
    expect(names.sort()).toEqual(shown.quick_replies.map((reply) => reply.button).sort());
  });
  it("shows yes and no first, and the rest behind the server's own words", () => {
    const page = draw(HINDI_OFFER);
    expect(page).toContain(">हाँ</button>");
    expect(page).toContain(">कुछ और</button>");
    expect(page).not.toContain("दोपहर</button>");
  });
  it("shows an answer even when the message of its offer is not here", () => {
    expect(draw({ ...HINDI_OFFER, offer: null })).toContain(">हाँ</button>");
  });
  it("shows a single choice at once", () => {
    const only = chat({ quick_replies: chat().quick_replies.slice(-1) });
    expect(draw(only)).toContain(">Talk to a person</button>");
  });
  it("disappear while a message is on its way, but STOP and the box stay", () => {
    const page = draw(HINDI_OFFER, { waiting: true });
    expect(page).not.toContain(">हाँ</button>");
    expect(page).toContain(PHONE.stop.hi);
    expect(page).toContain("<input");
    expect(page).not.toContain("disabled");
  });
  it("reads a day in all languages", () => {
    expect(dayParts("Sat 26 Dec")).toEqual(["Sat", "26", "Dec"]);
    expect(dayParts("शनि 26 दिसंबर")).toEqual(["शनि", "26", "दिसंबर"]);
    expect(dayParts("சனி 26 டிசம்பர்")).toEqual(["சனி", "26", "டிசம்பர்"]);
    expect(dayParts("soon")).toEqual(["", "soon", ""]);
  });
});

describe("after STOP", () => {
  const over = draw({ ...HINDI_OFFER, opted_out: true, closed: true, status: "opted_out" });
  it("has nothing to press and nowhere to write", () => {
    expect(over).not.toMatch(/<(button|input|form)/);
    expect(over).toContain(PHONE.over.hi);
  });
});

describe("a booking that is not proven", () => {
  it.each(LANGUAGES)("never says booked in %s", (language) => {
    const page = draw(chat({ status: "confirming", language, quick_replies: [], messages: [] }));
    expect(page).toContain(PHONE.check[language]);
    expect(page).not.toContain(PHONE.has[language]);
    expect(page.replace(PHONE.check[language], "")).not.toMatch(/booked|book |तय|பதிவா/i);
  });
  it("gets the mark of proof only with a proven message", () => {
    const told = ours("Done. Mon 28 Dec, morning.", { proven: MON, shown: ["Mon 28 Dec", "morning"] });
    expect(draw(chat({ messages: [told] }))).toContain(PHONE.has.en);
    expect(draw(chat({ messages: [told] }))).toContain("<b>Mon 28 Dec</b>");
    expect(draw(chat({ messages: [{ ...told, proven: null }] }))).not.toContain(PHONE.has.en);
  });
});

describe("messages", () => {
  it("shows long Tamil in full, with its language", () => {
    const long = "வீட்டு எண் பன்னிரண்டு, பெருமாள் கோவில் தெருவுக்குப் பக்கத்தில், பழைய தபால் நிலையத்திற்கு எதிரே ".repeat(8);
    expect(draw(chat({ messages: [ours(long)] }))).toContain(`<p lang="ta">${long}</p>`);
  });
  it("tells the language of each message by its script", () => {
    expect(langOf("कल शाम", "en")).toBe("hi");
    expect(langOf("kal shaam", "hi-Latn")).toBe("hi-Latn");
    expect(langOf("STOP", "ta")).toBe("en");
  });
  it("keeps a message that was not sent, with a way to send it again", () => {
    const body = { client_id: "made-up-9", text: "kal shaam" };
    const why = new ApiFailure(0, "offline", "");
    const each = { body, text: "kal shaam", at: 0, state: "failed", why, arrived: false };
    const page = draw(chat(), { outgoing: [each] });
    for (const words of ["kal shaam", "Not sent.", "No connection.", "Send again"]) expect(page).toContain(words);
  });
  it("shows an earlier result that was told again", () => {
    expect(draw(chat(), { repeated: ["Told again"] })).toContain("Told again");
  });
  it("says when a person answers", () => {
    expect(draw(chat({ answered_by: "person" }))).toContain(PHONE.person.en);
  });
});

it("as a picture has nothing that takes the focus", () => {
  const picture = renderToStaticMarkup(<Phone handle={stillChat(HINDI_OFFER)} still />);
  expect(picture).not.toMatch(/<(button|input|a|form|select)|tabindex/i);
  expect(picture).toContain("हाँ");
});
it("says what to do when the link is over", () => {
  expect(draw(chat(), { state: "gone" })).toContain("This link no longer works");
});
it("has its fixed words in four languages", () => {
  for (const words of Object.values(PHONE)) {
    for (const language of LANGUAGES) expect(words[language].trim()).not.toBe("");
    expect(words.hi).toMatch(/[\u0900-\u097f]/);
    expect(words.ta).toMatch(/[\u0b80-\u0bff]/);
  }
});

describe("STOP when things go wrong", () => {
  const stop = (text?: string) => ({
    body: { client_id: "s", ...(text === undefined ? { button: "stop" } : { text }) },
    text: "STOP",
    at: 0,
    state: "failed" as const,
    why: null,
    arrived: false,
  });
  it("can be pressed before anything has loaded, once we know that the connection is bad", () => {
    const page = renderToStaticMarkup(
      <Phone handle={stillChat(chat(), { chat: undefined, state: "loading", stale: true })} />,
    );
    expect(page).toContain(PHONE.offline.en);
    expect(page).toContain(`>${PHONE.stop.en}</button>`);
  });
  it.each([["pressed", undefined], ["typed", "stop"]])("says that a %s one is lost with its link", (_, text) => {
    const page = draw(chat(), { state: "gone", linked: false, outgoing: [stop(text)] });
    expect(page).toContain("Your STOP did not get through.");
  });
  it("says nothing about STOP when nobody sent one", () => {
    const page = draw(chat(), { state: "gone", linked: false });
    expect(page).toContain("This link no longer works");
    expect(page).not.toContain("STOP");
  });
});
