/* The customer: a visitor who plays one, and the page that a real customer gets. */

import type { Page } from "@playwright/test";
import { expect, test } from "./world";

const phone = (page: Page) => page.getByRole("region", { name: "The customer’s phone" });
const box = (page: Page) => phone(page).getByRole("textbox");
const talk = (page: Page) => phone(page).getByRole("log");
const headline = (page: Page) => page.getByRole("heading", { level: 1 });
const stamp = (page: Page) => page.getByRole("img", { name: /CHECKED/ });
const yes = (page: Page) => phone(page).getByRole("button", { name: "Yes", exact: true });

async function type(page: Page, text: string) {
  await box(page).fill(text);
  await box(page).press("Enter");
}

async function stop(page: Page) {
  await phone(page).getByRole("button", { name: "Stop messages" }).click();
  await page.getByRole("group", { name: "Stop all messages?" }).getByRole("button", { name: "Stop messages" }).click();
}

/** "Nothing is booked yet" is honest. Any other "booked" would be a promise. */
async function promisesNothing(page: Page) {
  await expect(stamp(page)).toHaveCount(0);
  const text = await page.locator("body").innerText();
  const rest = text.replace(/(nothing is|not|don’t say it’s|not told that it’s) booked/gi, "");
  expect(rest).not.toMatch(/booked|scheduled/i);
}

/** The parcel on the page, as the visitor's own desk has it. */
async function caseOf(page: Page) {
  const reply = await page.request.get(`/api/desk/cases/${page.url().split("/").pop()}`);
  return (await reply.json()) as { shipment: { awb: string }; chat: { conversation_id: string } };
}
const awbOf = async (page: Page): Promise<string> => (await caseOf(page)).shipment.awb;

/** A request that changes something, as the visitor's own page would send it. */
async function change(page: Page, path: string) {
  const { csrf_token } = (await (await page.request.get("/api/session")).json()) as {
    csrf_token: string;
  };
  return page.request.post(path, {
    headers: { "X-CSRF-Token": csrf_token, Origin: new URL(page.url()).origin },
  });
}
async function skipAnHour(page: Page): Promise<unknown> {
  const { conversation_id } = (await caseOf(page)).chat;
  return (await change(page, `/api/demo/chats/${conversation_id}/skip-wait`)).json();
}

test("from the start page to the stamp, with one booking", async ({ person, outside }) => {
  const page = await person();
  await outside.wait(62); // a fresh minute of calls to the courier
  await page.goto("/");
  await page.getByRole("button", { name: "Try it as the customer" }).click();
  await expect(headline(page)).toHaveText("You missed a delivery. Pick a new day.", {
    timeout: 25_000,
  });
  const awb = await awbOf(page);

  await phone(page).getByRole("button", { name: /Mon 28/ }).click();
  await expect(headline(page)).toHaveText(/^Say yes to Mon 28 Dec/);
  await phone(page).getByRole("button", { name: "Something else" }).click();
  await phone(page).getByRole("button", { name: "Afternoon" }).click();
  await expect(headline(page)).toHaveText("Say yes to Mon 28 Dec, afternoon.");
  await promisesNothing(page);
  expect((await outside.record(awb)).bookings).toBe(0);

  await outside.faults(["slow"], "reattempt");
  await yes(page).click();
  await expect(headline(page)).toHaveText("Booking it with the courier.");
  await promisesNothing(page);

  await expect(headline(page)).toHaveText("Booked, and the courier has it.", { timeout: 30_000 });
  await expect(stamp(page)).toBeVisible();
  await expect(phone(page).getByText("The courier has this")).toBeVisible();
  const record = await outside.record(awb);
  expect(record.bookings).toBe(1);
  expect(record.next_attempt).toMatchObject({ date: "2026-12-28", slot: "afternoon" });
});

const TYPED = [
  {
    name: "Hindi",
    parcel: { language: "hi", city: "Varanasi", brand: "Tulsi Home" },
    wish: "सोमवार सुबह",
    offer: "सोम 28 दिसंबर",
    yes: "हाँ",
    proven: "कूरियर के पास यह दर्ज है",
  },
  {
    name: "Tamil",
    parcel: { language: "ta", city: "Madurai", brand: "Kaveri Kitchen" },
    wish: "திங்கள் காலை",
    offer: "திங்கள் 28 டிசம்பர்",
    yes: "ஆம்",
    proven: "கூரியரிடம் இது பதிவாகியுள்ளது",
  },
];
for (const { name, parcel, wish, offer, yes: agreed, proven } of TYPED) {
  test(`books by typing only, in ${name}`, async ({ person, outside }) => {
    const { awb, token } = await outside.parcel(parcel);
    const page = await person();
    await page.goto(`/chat/${token}`);
    await type(page, wish);
    await expect(phone(page).getByText(offer).last()).toBeVisible();
    await expect(phone(page).getByText(proven)).toHaveCount(0);
    expect((await outside.record(awb)).bookings).toBe(0);
    await type(page, agreed);
    await expect(phone(page).getByText(proven)).toBeVisible();
    const record = await outside.record(awb);
    expect(record.bookings).toBe(1);
    expect(record.next_attempt).toMatchObject({ date: "2026-12-28", slot: "morning" });
  });
}

test("two quick presses on yes make one booking", async ({ person, outside }) => {
  const { awb, token } = await outside.parcel();
  await outside.say(token, "Monday morning");
  const page = await person();
  await page.goto(`/chat/${token}`);
  await yes(page).dblclick();
  await expect(phone(page).getByText("The courier has this")).toBeVisible();
  expect((await outside.record(awb)).bookings).toBe(1);
});

test("an old yes button books nothing", async ({ person, outside }) => {
  const { awb, token } = await outside.parcel();
  await outside.say(token, "Monday morning");
  const page = await person();
  await page.goto(`/chat/${token}`);
  await expect(yes(page)).toBeVisible();

  // From here on this page hears no news, so its button stays the old one.
  await page.route(/\/api\/chat\/[^/]+\?/, () => undefined);
  await page.route(/\/api\/chat\/[^/]+$/, () => undefined);
  await outside.say(token, "no, Monday evening");
  await yes(page).click();
  await expect(phone(page).getByText(/Mon 28 Dec, evening/).last()).toBeVisible();
  await expect(yes(page)).toBeVisible();
  expect((await outside.record(awb)).bookings).toBe(0);

  await yes(page).click();
  await expect(phone(page).getByText("The courier has this")).toBeVisible();
  const record = await outside.record(awb);
  expect(record.bookings).toBe(1);
  expect(record.next_attempt).toMatchObject({ date: "2026-12-28", slot: "evening" });
});

test("no clear answer from the courier is no stamp, and later one booking", async ({
  person,
  outside,
  expected,
}) => {
  expected.push(/status of 503/);
  const page = await person();
  await outside.visit(page);
  const awb = await awbOf(page);
  await type(page, "Monday morning");
  await outside.faults(["slow"], "reattempt");
  await yes(page).click();
  await expect(headline(page)).toHaveText("Booking it with the courier.");
  await outside.outage("unreachable");
  await expect(headline(page)).toHaveText("No clear answer from the courier.", { timeout: 30_000 });
  await expect(page.getByText("No clear answer", { exact: true })).toBeVisible();
  await promisesNothing(page);

  await outside.outage(null);
  await expect(async () => {
    await outside.wait(60); // the server asks again after a minute or two
    await expect(headline(page)).toHaveText("Booked, and the courier has it.");
  }).toPass();
  await expect(stamp(page)).toBeVisible();
  expect((await outside.record(awb)).bookings).toBe(1);
});

test("STOP gets one goodbye and then silence", async ({ person, outside }) => {
  const { awb, token } = await outside.parcel();
  const page = await person();
  await page.goto(`/chat/${token}`);
  await stop(page);
  const goodbye = phone(page).getByText("We won't message you again.");
  await expect(goodbye).toBeVisible();
  await expect(box(page)).toHaveCount(0);
  await expect.poll(async () => (await outside.record(awb)).opted_out).toBe(true);

  // Whatever the customer still writes, nobody answers.
  const before = (await outside.phone(token)).messages.filter((each) => each.sender !== "customer");
  await outside.say(token, "Monday morning");
  await expect(talk(page).getByText("Monday morning")).toBeVisible();
  const after = (await outside.phone(token)).messages.filter((each) => each.sender !== "customer");
  expect(after).toEqual(before);
  await expect(goodbye).toHaveCount(1);
  expect((await outside.record(awb)).bookings).toBe(0);
});

test("STOP while a booking is on its way", async ({ person, outside }) => {
  const page = await person();
  await outside.visit(page);
  const awb = await awbOf(page);
  await type(page, "Monday morning");
  await outside.faults(["slow"], "reattempt");
  await yes(page).click();
  await expect(headline(page)).toHaveText("Booking it with the courier.");
  await stop(page);
  await expect(headline(page)).toHaveText("You will not hear from us again.");
  await expect(page.getByText("One goodbye, then silence. The courier knows too.")).toBeVisible({
    timeout: 30_000,
  });
  await expect(box(page)).toHaveCount(0);
  const record = await outside.record(awb);
  expect(record.opted_out).toBe(true);
  expect(record.bookings).toBeLessThanOrEqual(1);
  await expect(talk(page).getByRole("listitem").last()).toContainText("We won't message you again.");
  await expect(talk(page)).not.toContainText("scheduled for");
  expect(await skipAnHour(page)).toEqual({ moved: false }); // no reminder waits any more
});

test("STOP without a connection gets through when it is back", async ({
  person,
  outside,
  expected,
}) => {
  expected.push(/ERR_INTERNET_DISCONNECTED/);
  const { awb, token } = await outside.parcel();
  const page = await person();
  await page.goto(`/chat/${token}`);
  await expect(box(page)).toBeVisible();
  await page.context().setOffline(true);
  await stop(page);
  await expect(page.getByRole("alert")).toContainText("We keep trying.");
  expect((await outside.record(awb)).opted_out).toBe(false);
  await page.context().setOffline(false);
  await expect(phone(page).getByText("We won't message you again.")).toHaveCount(1);
  await expect.poll(async () => (await outside.record(awb)).opted_out).toBe(true);
});

test("a message that was not sent can be sent again, once", async ({
  person,
  outside,
  expected,
}) => {
  expected.push(/ERR_INTERNET_DISCONNECTED/);
  const { token } = await outside.parcel();
  const page = await person();
  await page.goto(`/chat/${token}`);
  await expect(box(page)).toBeVisible();
  await page.context().setOffline(true);
  await type(page, "Monday morning");
  await expect(page.getByRole("alert")).toContainText("Not sent. No connection.");
  await page.context().setOffline(false);
  await page.getByRole("button", { name: "Send again" }).click();
  await expect(yes(page)).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(talk(page).getByText("Monday morning", { exact: true })).toHaveCount(1);
  const { messages } = await outside.phone(token);
  expect(messages.filter((each) => each.sender === "customer")).toHaveLength(1);
});

test("a replaced link says so on the old page", async ({ person, outside, expected }) => {
  expected.push(/status of 404/);
  const { token, conversation_id } = await outside.parcel();
  const page = await person();
  await page.goto(`/chat/${token}`);
  await expect(box(page)).toBeVisible();
  const newer = await outside.link(conversation_id);
  await expect(page.getByRole("heading", { name: "This link no longer works" })).toBeVisible();
  await expect(box(page)).toHaveCount(0);
  await page.goto(`/chat/${newer.token}`);
  await expect(box(page)).toBeVisible();
});

test("new messages leave the text, the focus and the place alone", async ({
  person,
  agent,
  outside,
}) => {
  const { token, case_id } = await outside.parcel();
  for (const wish of ["Monday morning", "no, Monday evening", "no, Monday afternoon"]) {
    await outside.say(token, wish);
  }
  const page = await person();
  await page.setViewportSize({ width: page.viewportSize()?.width ?? 390, height: 600 });
  await page.goto(`/chat/${token}`);
  await expect(yes(page)).toBeVisible();
  await box(page).pressSequentially("half a tho");
  await talk(page).hover();
  await page.mouse.wheel(0, -5_000);
  const place = () => talk(page).evaluate((log) => log.scrollTop);
  await expect.poll(place).toBe(0);

  const desk = await agent("agent-one");
  await desk.goto(`/desk/${case_id}`);
  await desk.getByRole("button", { name: "Take over" }).click();
  await desk.getByRole("textbox", { name: "Message to the customer" }).fill("We look into it.");
  await desk.getByRole("button", { name: "Send", exact: true }).click();
  await expect(talk(page).getByText("We look into it.")).toBeAttached();
  expect(await place()).toBe(0);
  await expect(box(page)).toHaveValue("half a tho");
  await expect(box(page)).toBeFocused();

  await outside.say(token, "thank you"); // the same person, on another phone
  await expect(talk(page).getByText("thank you")).toBeAttached();
  expect(await place()).toBe(0);
});

test("two visitors never see each other's parcels", async ({
  person,
  outside,
  expected,
}) => {
  test.slow(); // ten parcels
  expected.push(/status of 404/);
  const [one, two] = [await person(), await person()];
  const [mine, theirs] = [await outside.visit(one), await outside.visit(two)];
  const awbs = theirs.map((each) => each.awb);
  expect(mine.filter((each) => awbs.includes(each.awb))).toEqual([]);

  const [foreign] = theirs;
  if (foreign === undefined) throw new Error("the other visitor has no parcel");
  await one.goto(`/desk/${foreign.case_id}`);
  await expect(one.getByText("This parcel is not in your list")).toBeVisible();
  await expect(one.locator("body")).not.toContainText(foreign.awb);
  await one.goto(`/try/${foreign.case_id}`);
  await expect(one).not.toHaveURL(new RegExp(foreign.case_id));
  await one.goto(`/chat/${foreign.conversation_id}`);
  await expect(one.getByText("This link no longer works")).toBeVisible();
  expect((await one.request.get(`/api/desk/cases/${foreign.case_id}`)).status()).toBe(404);
  const link = await change(one, `/api/demo/chats/${foreign.conversation_id}/link`);
  expect(link.status()).toBe(404);
});
