/* The operator desk: who comes first, and one case from taking it over to giving it back. */

import type { Page } from "@playwright/test";
import { expect, test, type Outside, type Parcel } from "./world";

const PERSON = "I want to talk to a person";
const headline = (page: Page) => page.getByRole("heading", { level: 1 });
const button = (page: Page, name: string | RegExp) =>
  page.getByRole("button", { name, exact: typeof name === "string" });
const box = (page: Page) => page.getByRole("textbox", { name: "Message to the customer" });
const conversation = (page: Page) => page.getByRole("region", { name: "Conversation" });
const filter = (page: Page) => page.locator("summary", { hasText: "Filter" });
const stamp = (page: Page) => page.getByRole("img", { name: /CHECKED/ });
const row = (page: Page, { awb }: Pick<Parcel, "awb">) =>
  page.getByRole("link").filter({ hasText: awb });

async function takeOver(page: Page, parcel: Pick<Parcel, "case_id">) {
  await page.goto(`/desk/${parcel.case_id}`);
  await button(page, "Take over").click();
  await expect(button(page, "Give back")).toBeVisible();
  await page.getByRole("tab", { name: "Message" }).click(); // a likely offer may lie on top
  await expect(box(page)).toBeVisible();
}

/** A brand of its own, so the parcels of other tests stay out of the list. */
const newBrand = () => `Shop ${crypto.randomUUID().slice(0, 6)}`;
const ofBrand = (brand: string, more = "") => `/desk?brand=${encodeURIComponent(brand)}${more}`;

/* ---------------------------------------------------------------- the queue */

test("the queue: order, tabs, filters, marks and search", async ({ agent, outside }) => {
  test.slow(); // five parcels with a story each
  const brand = newBrand();
  const waiting = await outside.parcel({ brand });
  await outside.say(waiting.token, PERSON);
  const later = await outside.parcel({ brand });
  await outside.say(later.token, PERSON);
  const second = await outside.parcel({ brand, attempt: 2 });
  await outside.say(second.token, PERSON);
  const halfDone = await outside.parcel({ brand, reason: "ADDRESS_ISSUE" });
  await outside.say(halfDone.token, "House 14, near Hanuman Mandir, 999001");
  await outside.say(halfDone.token, { button: "yes" });
  const nobodyCame = await outside.parcel({ brand });
  await outside.say(nobodyCame.token, "nobody came");

  const page = await agent("agent-one");
  await page.goto("/desk");
  await filter(page).click();
  await page.getByLabel("Brand").selectOption(brand);
  await page.keyboard.press("Escape");

  // The second attempt first, then whoever waits longest.
  const rows = page.getByRole("main").getByRole("link").filter({ hasText: brand });
  await expect(rows.first()).toContainText(second.awb);
  const shown = await rows.allInnerTexts();
  const place = ({ awb }: Parcel) =>
    shown.findIndex((text) => text.replace(/\s/g, "").includes(awb.replace(/\s/g, "")));
  expect(place(second)).toBe(0);
  expect(place(waiting)).toBeGreaterThan(0);
  expect(place(later)).toBeGreaterThan(place(waiting));
  await expect(row(page, second)).toContainText("2nd attempt");
  await expect(row(page, waiting)).toContainText("Asks for a person.");

  await page.getByRole("tab", { name: /^All/ }).click();
  await expect(rows).toHaveCount(5);
  await expect(row(page, halfDone)).toContainText("No delivery booked");
  await expect(row(page, nobodyCame)).toContainText("Says nobody came");
  await page.getByRole("tab", { name: /^Running/ }).click();
  await expect(row(page, waiting)).toHaveCount(0);

  await page.getByRole("tab", { name: /^All/ }).click();
  await filter(page).click();
  for (const [mark, parcel] of [
    ["No delivery booked", halfDone],
    ["2nd attempt", second],
    ["Says nobody came", nobodyCame],
  ] as const) {
    await page.getByLabel("Marked").selectOption(mark);
    await expect(rows).toHaveCount(1);
    await expect(row(page, parcel)).toBeVisible();
  }
  await page.getByLabel("Marked").selectOption("Any");
  await page.keyboard.press("Escape");
  await expect(rows).toHaveCount(5);

  await page.getByRole("searchbox", { name: "Search an AWB" }).fill(later.awb.slice(-4));
  await expect(rows).toHaveCount(1);
  await expect(row(page, later)).toBeVisible();
  await page.reload(); // the address holds what was chosen
  await expect(rows).toHaveCount(1);
});

test("the day stands on one line, and equally high, on all three copies", async ({ agent, outside }, info) => {
  test.skip(info.project.name !== "desktop", "It sets every width itself.");
  const parcel = await outside.parcel();
  await outside.say(parcel.token, "Monday morning");
  await outside.say(parcel.token, { button: "yes" });
  const page = await agent("agent-one");
  await page.goto(`/desk/${parcel.case_id}`);
  const days = page.getByTestId("bill").locator("[data-copy] b");
  await expect(days).toHaveCount(3, { timeout: 30_000 });
  for (const width of [1440, 1366, 1280, 1241, 1024, 861, 390]) {
    await page.setViewportSize({ width, height: 900 });
    // The copies glide for half a second when they are joined.
    await expect
      .poll(() => days.evaluateAll((all) => new Set(all.map((each) => Math.round(each.getBoundingClientRect().top))).size), { message: `tops at ${width}` })
      .toBe(1);
    const lines = await days.evaluateAll((all) => all.map((each) => each.getBoundingClientRect().height / parseFloat(getComputedStyle(each).fontSize)));
    expect(Math.max(...lines), `lines at ${width}`).toBeLessThan(1.5);
  }
});

test("Sync reads the courier's records and says when", async ({ agent, outside }) => {
  await outside.wait(330); // longer than the pause after an earlier one
  const page = await agent("agent-one");
  await page.goto("/desk");
  await button(page, "Sync now").filter({ visible: true }).click();
  await expect(button(page, "Just read").filter({ visible: true })).toBeDisabled({
    timeout: 30_000,
  });
  await expect(page.getByText(/^Courier read at \d\d:\d\d$/).filter({ visible: true })).toBeVisible();
});

test("the desk works with the keyboard alone", async ({ agent, outside }, info) => {
  test.skip(info.project.name !== "desktop", "A phone has no such keys.");
  const brand = newBrand();
  const first = await outside.parcel({ brand });
  await outside.say(first.token, PERSON);
  const next = await outside.parcel({ brand });
  await outside.say(next.token, PERSON);
  const page = await agent("agent-one");
  await page.goto(ofBrand(brand));
  await expect(row(page, next)).toBeVisible();

  await page.keyboard.press("j");
  await expect(row(page, first)).toBeFocused();
  await page.keyboard.press("j");
  await expect(row(page, next)).toBeFocused();
  await page.keyboard.press("k");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowUp");
  await expect(row(page, first)).toBeFocused();
  await page.keyboard.press("/");
  await expect(page.getByRole("searchbox")).toBeFocused();
  await page.keyboard.type("jt"); // letters in a box are only letters
  await expect(page.getByRole("searchbox")).toHaveValue("jt");
  await page.getByRole("searchbox").fill("");

  await row(page, first).focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(new RegExp(first.case_id));
  await expect(button(page, "Take over")).toBeVisible();
  await page.keyboard.press("j");
  await expect(page).toHaveURL(new RegExp(next.case_id));
  await page.keyboard.press("k");
  await expect(page).toHaveURL(new RegExp(first.case_id));
  await expect(button(page, "Take over")).toBeEnabled();
  await page.keyboard.press("t");
  await expect(box(page)).toBeVisible();
  await expect(page.getByText("You answer", { exact: true })).toBeVisible();
});

/* ---------------------------------------------------------------- two people, one chat */

test("T15: two operators take over at the same moment", async ({ agent, outside, expected }) => {
  expected.push(/status of 409/);
  const parcel = await outside.parcel();
  await outside.say(parcel.token, PERSON);
  const [one, two] = [await agent("agent-one"), await agent("agent-two")];
  // Both have typed something here before.
  for (const [page, text] of [[one, "from one"], [two, "from two"]] as const) {
    await takeOver(page, parcel);
    await box(page).fill(text);
    await button(page, "Give back").click();
    await expect(button(page, "Take over")).toBeEnabled();
  }
  await expect(one.getByText("agent-two gave the chat back.")).toBeVisible();

  await Promise.all([one, two].map((page) => button(page, "Take over").click()));
  const oneHasIt = async () => (await button(one, "Give back").count()) > 0;
  const twoHasIt = async () => (await button(two, "Give back").count()) > 0;
  await expect.poll(async () => Number(await oneHasIt()) + Number(await twoHasIt())).toBe(1);
  const [loser, winner] = (await oneHasIt()) ? [two, "agent-one"] : [one, "agent-two"];
  await expect(loser.getByRole("alert")).toHaveText(
    `Too late. ${winner} took over a moment before you. Your click changed nothing.`,
  );
  await expect(button(loser, "Send")).toBeDisabled();
  await expect(box(one)).toHaveValue("from one");
  await expect(box(two)).toHaveValue("from two");
  const { messages } = await outside.phone(parcel.token);
  expect(messages.some((each) => each.sender === "person")).toBe(false);
});

test("T5: a take over while the answer is being made", async ({ agent, outside }) => {
  const parcel = await outside.parcel({ reason: "ADDRESS_ISSUE" });
  const page = await agent("agent-one");
  await page.goto(`/desk/${parcel.case_id}`);
  await expect(button(page, "Take over")).toBeEnabled();
  const before = (await outside.phone(parcel.token)).messages.length;

  // The automation asks the courier about a pincode that it does not know yet. That takes a while.
  await outside.faults(["slow", "slow"], "pincode", "read");
  const pincode = 100_000 + Math.floor(Math.random() * 800_000);
  let done = false;
  const answered = outside
    .say(parcel.token, `House 14, near Hanuman Mandir, ${pincode}`)
    .finally(() => (done = true));
  await expect(conversation(page).getByText("hidden").first()).toBeAttached();
  await button(page, "Take over").click();
  await expect(button(page, "Give back")).toBeVisible();
  expect(done, "the answer was still being made").toBe(false);
  await answered;
  await outside.say(parcel.token, "Monday morning");
  const { messages } = await outside.phone(parcel.token);
  expect(messages.slice(before).map((each) => each.sender)).toEqual(["customer", "customer"]);
});

/* ---------------------------------------------------------------- one case */

test("T13: a promise about money is refused and stays in the box", async ({
  person,
  agent,
  outside,
  expected,
}) => {
  expected.push(/status of 4(09|22)/);
  const parcel = await outside.parcel();
  await outside.say(parcel.token, PERSON);
  const customer = await person();
  await customer.goto(`/chat/${parcel.token}`);
  const page = await agent("agent-one");
  await takeOver(page, parcel);
  await box(page).fill("We give you 10% off");
  await button(page, "Send").click();
  await expect(page.getByRole("alert")).toHaveText(
    "Not sent. “10%” sounds like money, and nobody here can promise that. Change the text.",
  );
  await expect(box(page)).toHaveValue("We give you 10% off");

  await box(page).fill("We look into it.");
  await button(page, "Send").click();
  await expect(customer.getByText("We look into it.")).toBeVisible();
  await expect(customer.getByText("10%")).toHaveCount(0);
});

test("an offer by a person, a yes, one booking and a stamp on both sides", async ({
  person,
  outside,
}) => {
  const customer = await person();
  const [parcel] = (await outside.visit(customer)).filter((each) =>
    customer.url().endsWith(each.case_id),
  );
  if (parcel === undefined) throw new Error("the page shows no parcel");
  const phone = customer.getByRole("region", { name: "The customer’s phone" });
  await phone.getByRole("textbox").fill(PERSON);
  await phone.getByRole("textbox").press("Enter");
  await expect(headline(customer)).toHaveText("A person takes over from here.");

  const desk = await customer.context().newPage();
  await takeOver(desk, parcel);
  await desk.getByRole("tab", { name: "New time" }).click();
  await button(desk, "Mon 28").click();
  await button(desk, "Morning").click();
  await button(desk, "Offer Mon 28 Dec, morning").click();
  await expect(headline(customer)).toHaveText("An operator made you an offer.");
  await expect(button(desk, /^Book /)).toHaveCount(0);

  await phone.getByRole("button", { name: "Yes", exact: true }).click();
  await expect(headline(customer)).toHaveText("You said yes. The operator books it.");
  await expect(stamp(customer)).toHaveCount(0);
  expect((await outside.record(parcel.awb)).bookings).toBe(0);

  await button(desk, "Book Mon 28 Dec, morning").click();
  await expect(stamp(desk)).toBeVisible({ timeout: 20_000 });
  await expect(stamp(customer)).toBeVisible();
  const record = await outside.record(parcel.awb);
  expect(record.bookings).toBe(1);
  expect(record.next_attempt).toMatchObject({ date: "2026-12-28", slot: "morning" });
});

test("a visitor sees the offer on the phone beside the case", async ({ person, outside }) => {
  const page = await person();
  const [parcel] = await outside.visit(page);
  if (parcel === undefined) throw new Error("no parcel");
  await takeOver(page, parcel);
  await page.getByRole("tab", { name: "New time" }).click();
  await button(page, "Mon 28").click();
  await button(page, "Morning").click();
  await button(page, "Offer Mon 28 Dec, morning").click();
  const phone = page.getByRole("region", { name: "The customer’s phone" });
  await phone.getByRole("button", { name: /^(Yes|Haan|हाँ|ஆம்)$/ }).click();
  await expect(button(page, "Book Mon 28 Dec, morning")).toBeVisible();
});

test("after giving back, the automation answers again", async ({ agent, outside }) => {
  const parcel = await outside.parcel();
  await outside.say(parcel.token, PERSON);
  const page = await agent("agent-one");
  await takeOver(page, parcel);
  const quiet = await outside.say(parcel.token, "Monday morning");
  expect(quiet.messages.at(-1)?.sender).toBe("customer");
  await expect(conversation(page).getByText("Monday morning")).toBeVisible();
  await button(page, "Give back").click();
  await expect(page.getByText("You gave the chat back. Automatic replies are on.")).toBeVisible();
  const { messages, offer_id } = await outside.say(parcel.token, "Monday afternoon");
  expect(messages.at(-1)?.sender).toBe("assistant");
  expect(offer_id).not.toBeNull();
});

/** A yes whose booking got no clear answer for more than half an hour. */
async function inDoubt(outside: Outside, fault: "error_before" | "error_after"): Promise<Parcel> {
  const parcel = await outside.parcel();
  await outside.say(parcel.token, "Monday morning");
  await outside.faults([fault], "reattempt");
  const answered = outside.say(parcel.token, { button: "yes" });
  const tries = async () => (await outside.phone(parcel.token)).proof.booking.tries;
  await expect.poll(tries, { intervals: [50] }).toBe(1);
  await outside.outage("unreachable"); // from now on not even their record can be read
  await answered;
  await outside.wait(1_900);
  return parcel;
}
async function checkAgain(page: Page, parcel: Parcel, outside: Outside) {
  await page.goto(`/desk/${parcel.case_id}`);
  await expect(headline(page)).toHaveText(WAITED_TOO_LONG, { timeout: 40_000 });
  await expect(stamp(page)).toHaveCount(0);
  await outside.outage(null);
  await button(page, "Check the courier again").click();
}
const WAITED_TOO_LONG = "No clear answer from the courier for too long.";

test("check the courier again: nothing found", async ({ agent, outside }) => {
  test.slow(); // the worker needs a moment after the long wait
  const parcel = await inDoubt(outside, "error_before");
  const page = await agent("agent-one");
  await checkAgain(page, parcel, outside);
  await expect(page.getByText(/^The courier’s record does not show this change\./)).toBeVisible();
  await expect(stamp(page)).toHaveCount(0);
  await expect(button(page, "Check the courier again")).toBeVisible();
  expect((await outside.record(parcel.awb)).bookings).toBe(0); // looking sends nothing
});

test("check the courier again: something else found", async ({ agent, outside }) => {
  test.slow();
  const parcel = await inDoubt(outside, "error_before");
  await outside.change(parcel.awb, { next_attempt: { date: "2026-12-26", slot: "evening" } });
  const page = await agent("agent-one");
  await checkAgain(page, parcel, outside);
  await expect(page.getByRole("img", { name: /DIFFERENT/ })).toBeVisible();
  await expect(page.getByText("Still a different time. Agree on a time with the customer.")).toBeVisible();
  await expect(stamp(page)).toHaveCount(0);
  expect((await outside.record(parcel.awb)).bookings).toBe(0);
});

test("check the courier again: the headline tells what was found", async ({ agent, outside }) => {
  test.slow();
  const parcel = await inDoubt(outside, "error_before");
  await outside.change(parcel.awb, { next_attempt: { date: "2026-12-26", slot: "evening" } });
  const page = await agent("agent-one");
  await checkAgain(page, parcel, outside);
  await expect(page.getByRole("img", { name: /DIFFERENT/ })).toBeVisible();
  await expect(headline(page)).toHaveText("The courier has a different time than we sent.");
});

test("check the courier again: proven", async ({ agent, outside }) => {
  test.slow();
  const parcel = await inDoubt(outside, "error_after");
  const page = await agent("agent-one");
  await checkAgain(page, parcel, outside);
  await expect(stamp(page)).toBeVisible();
  expect((await outside.record(parcel.awb)).bookings).toBe(1);
});

test("another recipient: nothing can be sent before the confirmation", async ({
  agent,
  outside,
}) => {
  const parcel = await outside.parcel();
  await outside.say(parcel.token, "Monday morning");
  await outside.change(parcel.awb, { phone: "9000077777" });
  await outside.wait(330);
  const page = await agent("agent-one");
  await page.goto("/desk"); // a phone has the button only here
  await button(page, "Sync now").filter({ visible: true }).click();
  await row(page, parcel).click();
  await expect(headline(page)).toHaveText("The parcel now has another recipient.", {
    timeout: 30_000,
  });
  await button(page, "Take over").click();
  await expect(button(page, "Confirm the recipient")).toBeVisible();
  await expect(box(page)).toHaveCount(0);
  await expect(page.getByRole("tab", { name: "New time" })).toHaveCount(0);
  await expect(button(page, /^(Send|Offer|Book)/)).toHaveCount(0);
  await button(page, "Confirm the recipient").click();
  await expect(box(page)).toBeVisible();
  await box(page).fill("Hello, this is about your parcel.");
  await expect(button(page, "Send")).toBeEnabled();
});

test("how did this happen: the story in order", async ({ agent, outside }) => {
  const parcel = await outside.parcel();
  await outside.say(parcel.token, "Monday morning");
  await outside.say(parcel.token, { button: "yes" });
  const page = await agent("agent-one");
  await page.goto(`/desk/${parcel.case_id}`);
  await expect(stamp(page)).toBeVisible();
  await button(page, "How did this happen?").click();
  const story = page.getByRole("dialog", { name: "Why the courier has Mon 28 Dec, morning" });
  await expect(story).toBeVisible();
  const lines = (await story.getByRole("listitem").allInnerTexts()).join("\n");
  const inOrder = [
    "The customer wrote “Monday morning”",
    "We offered exactly this",
    "The customer said yes",
    "Try 1",
    "Mon 28 Dec, morning",
  ];
  let from = 0;
  for (const part of inOrder) {
    const at = lines.indexOf(part, from);
    expect(at, `${part} comes after the parts before it, in:\n${lines}`).toBeGreaterThanOrEqual(from);
    from = at + part.length;
  }
  await page.keyboard.press("Escape");
  await expect(story).toHaveCount(0);
});

test("how did this happen: closing it gives the focus back", async ({ agent, outside }) => {
  const parcel = await outside.parcel();
  await outside.say(parcel.token, "Monday morning");
  await outside.say(parcel.token, { button: "yes" });
  const page = await agent("agent-one");
  await page.goto(`/desk/${parcel.case_id}`);
  await button(page, "How did this happen?").click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(button(page, "How did this happen?")).toBeFocused();
});

test("a new message leaves the draft, the focus and the place alone", async ({ agent, outside }) => {
  const parcel = await outside.parcel();
  for (const wish of ["Monday morning", "no, Monday evening", "no, Monday afternoon", PERSON]) {
    await outside.say(parcel.token, wish);
  }
  const page = await agent("agent-one");
  await page.setViewportSize({ width: page.viewportSize()?.width ?? 390, height: 700 });
  await takeOver(page, parcel);
  await box(page).pressSequentially("half a tho");
  const first = conversation(page).getByText("First message");
  await conversation(page).hover();
  await page.mouse.wheel(0, -5_000);
  await expect(first).toBeInViewport();
  const place = async () => (await first.boundingBox())?.y;
  let before = await place();
  await expect // the wheel rolls out
    .poll(async () => {
      const [last, now] = [before, await place()];
      before = now;
      return now === last;
    })
    .toBe(true);

  await outside.say(parcel.token, "are you there");
  await expect(conversation(page).getByText("are you there")).toBeAttached();
  expect(await place()).toBe(before);
  await expect(box(page)).toHaveValue("half a tho");
  await expect(box(page)).toBeFocused();
});

test("no phone number, name or address at the desk", async ({ agent, outside }) => {
  const brand = newBrand();
  const parcel = await outside.parcel({ brand, reason: "ADDRESS_ISSUE", phone: "9000054321" });
  await outside.say(parcel.token, "House 14, near Hanuman Mandir, 999001");
  await outside.say(parcel.token, { button: "yes" });
  await outside.say(parcel.token, "call me on 9876543210");
  const page = await agent("agent-one");
  const secret = /9000054321|9876543210|Test Naam|House 14|Hanuman|999001/;
  for (const path of [ofBrand(brand, "&tab=all"), `/desk/${parcel.case_id}`, "/results", "/settings"]) {
    await page.goto(path);
    await expect(headline(page)).toBeVisible();
    if (path.startsWith("/desk/")) {
      await expect(conversation(page)).toContainText("call me on");
      await button(page, "How did this happen?").click();
      await expect(page.getByRole("dialog")).toBeVisible();
    }
    const all = await page.evaluate(() => {
      for (const each of document.querySelectorAll("details")) each.open = true;
      return document.documentElement.outerHTML + document.body.innerText;
    });
    expect(all, path).not.toMatch(secret);
  }
});
