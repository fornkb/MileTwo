/* What people without a mouse or without the picture need: the keyboard's place is never lost,
   news is told, and nothing that they can reach is out of sight. */

import type { Page } from "@playwright/test";
import { expect, test } from "./world";

const PERSON = "I want to talk to a person";
const phone = (page: Page) => page.getByRole("region", { name: "The customer’s phone" });
const talk = (page: Page) => phone(page).getByRole("log");
const headline = (page: Page) => page.getByRole("heading", { level: 1 });
const button = (page: Page, name: string | RegExp) =>
  page.getByRole("button", { name, exact: typeof name === "string" });

/** As the keyboard does it: the button has the focus, and Enter presses it. */
async function press(page: Page, name: string | RegExp) {
  await button(page, name).first().focus();
  await page.keyboard.press("Enter");
}
/** The focus is not back at the top of the page. */
const lost = (page: Page) =>
  page.evaluate(() => document.activeElement === null || document.activeElement === document.body);

test("the focus stays with the chat after a STOP", async ({ person, outside }) => {
  const page = await person();
  const { token } = await outside.parcel();
  await page.goto(`/chat/${token}`);
  await expect(headline(page)).toHaveText("Neem & Co");
  await expect(page).toHaveTitle(/^Neem & Co · /);

  await press(page, "Stop messages");
  const sure = page.getByRole("group", { name: /Stop all messages/ });
  await expect(sure).toBeVisible();
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Shift+Tab"); // out of the question, back to the button above it
  await page.keyboard.press("Escape");
  await expect(sure).toBeHidden();
  await expect(button(page, "Stop messages")).toBeFocused();

  await page.keyboard.press("Enter");
  await sure.getByRole("button", { name: "Stop messages" }).focus();
  await page.keyboard.press("Enter");
  await expect(phone(page)).toContainText("Messages are off.");
  await expect(talk(page)).toBeFocused();
});

test("the focus stays on the customer's side", async ({ person, outside }) => {
  const page = await person();
  await outside.visit(page);
  await expect(page).toHaveTitle(/^Customer’s side · /);
  await page.getByRole("button", { name: /kal shaam/ }).focus();
  await page.keyboard.press("Enter");
  await expect(phone(page).getByRole("button", { name: "Haan" })).toBeVisible(); // in the language they wrote
  await expect(page.locator("#now")).toBeFocused();

  const picker = page.locator("summary", { hasText: /Not reachable|Parcel/ }).first();
  await picker.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Your parcels" })).toBeVisible();
  await page.getByRole("link").filter({ hasText: "Address problem" }).first().focus();
  await page.keyboard.press("Enter");
  await expect(headline(page)).toHaveText("They could not find your house.");
  await expect(picker).toBeFocused();

  await page.keyboard.press("Enter"); // walking out of the list closes it
  await page.getByRole("link", { name: "Operator desk" }).focus();
  await expect(page.getByRole("heading", { name: "Your parcels" })).toBeHidden();
});

test("the focus stays at the desk after every action", async ({ agent, outside }) => {
  const parcel = await outside.parcel();
  await outside.say(parcel.token, PERSON);
  const page = await agent("agent-one");
  await page.goto(`/desk/${parcel.case_id}`);
  await expect(page).toHaveTitle(new RegExp(`^Parcel ${parcel.awb.slice(-4)} · `));
  const bar = page.locator("footer[data-act]");

  await press(page, "Take over");
  await expect(button(page, "Give back")).toBeVisible();
  await expect(bar).toBeFocused();
  await page.getByRole("tab", { name: "Message" }).click();
  await page.getByRole("textbox", { name: "Message to the customer" }).fill("One moment please");
  await press(page, "Send");
  await expect(page.getByRole("region", { name: "Conversation" })).toContainText("One moment please");
  expect(await lost(page)).toBe(false);

  // Tab goes past the tabs, the arrows and Home and End move between them.
  await page.getByRole("tab", { name: "Message" }).focus();
  await page.keyboard.press("End");
  await expect(page.getByRole("tab", { name: "Return" })).toBeFocused();
  await expect(page.getByRole("tabpanel", { name: "Return" })).toContainText("the order goes back");
  await page.keyboard.press("Home");
  await expect(page.getByRole("tab", { name: "Message" })).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("tab", { name: "New time" })).not.toBeFocused();

  await press(page, "Give back");
  await expect(button(page, "Take over")).toBeVisible();
  await expect(bar).toBeFocused();
});

test("the focus survives a change of page and of the filters", async ({ agent, outside }) => {
  const parcel = await outside.parcel();
  await outside.say(parcel.token, PERSON);
  const page = await agent("agent-one");
  await page.goto("/desk?tab=all&reason=ADDRESS_ISSUE");
  await expect(page).toHaveTitle(/^Queue · /);
  await press(page, "Address problem"); // the filter in use, which goes away
  await expect(page.locator("summary", { hasText: "Filter" })).toBeFocused();

  for (const name of ["Results", "Tests", "Settings", "Queue"]) {
    await page.getByRole("link", { name, exact: true }).focus();
    await page.keyboard.press("Enter");
    await expect(page).toHaveTitle(new RegExp(`^${name} · `));
    await expect(headline(page)).toBeFocused();
  }
});

test("a new message of the customer is told, an old one is not", async ({ agent, outside }) => {
  const parcel = await outside.parcel();
  await outside.say(parcel.token, PERSON);
  const page = await agent("agent-one");
  await page.goto(`/desk/${parcel.case_id}`);
  await expect(button(page, "Take over")).toBeVisible();
  const told = page.getByRole("status").filter({ hasText: "New message from the customer" });
  await expect(told).toHaveCount(0);
  await outside.say(parcel.token, "hello, please call me");
  await expect(told).toContainText("hello, please call me");
});

test("copying the explanation is confirmed where the reader is", async ({ agent, outside }) => {
  const parcel = await outside.parcel();
  await outside.say(parcel.token, "Monday morning");
  await outside.say(parcel.token, { button: "yes" });
  await outside.wait(5);
  const page = await agent("agent-one");
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto(`/desk/${parcel.case_id}`);
  await button(page, "How did this happen?").click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Copy for the client" }).click();
  await expect(dialog.getByRole("status")).toHaveText("Copied, without private details");
});

test("the search key works where the list has no room", async ({ agent, outside }, info) => {
  test.skip(info.project.name === "phone", "keys are for a computer");
  const parcel = await outside.parcel();
  await outside.say(parcel.token, PERSON);
  const page = await agent("agent-one");
  await page.setViewportSize({ width: 1000, height: 800 });
  await page.goto(`/desk/${parcel.case_id}`);
  await expect(headline(page)).toBeVisible();
  await page.keyboard.press("/");
  await expect(page).toHaveURL(/\/desk$/);
  await expect(page.getByRole("searchbox")).toBeFocused();
});

test("on a very low screen the box to write in stays in reach", async ({ person, outside }) => {
  const page = await person();
  const { token } = await outside.parcel({ language: "ta" });
  for (const [width, height] of [
    [640, 360],
    [390, 420],
    [320, 256],
  ] as const) {
    await page.setViewportSize({ width, height });
    await page.goto(`/chat/${token}`);
    const box = page.getByRole("textbox");
    await expect(box).toBeVisible();
    await phone(page).getByRole("banner").or(phone(page).locator("header")).getByRole("button").click();
    await box.scrollIntoViewIfNeeded();
    await expect(box).toBeInViewport({ ratio: 1 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
});

test("the desk's bill shows the whole Hindi and Tamil word", async ({ agent, outside }) => {
  const page = await agent("agent-one");
  for (const [language, day, yes] of [
    ["hi", "सोमवार सुबह", "हाँ सही है"],
    ["ta", "திங்கள் காலை", "ஆம் சரி"],
  ] as const) {
    const parcel = await outside.parcel({ language });
    await outside.say(parcel.token, day);
    await outside.say(parcel.token, yes);
    await page.goto(`/desk/${parcel.case_id}`);
    const words = page.getByTestId("bill").locator(`[lang=${language}]`);
    await expect(words).toHaveText(yes);
    // The letters are as high as the font says. All of that has to fit into the box that cuts.
    const [ink, room] = await words.evaluate((node) => {
      const pen = document.createElement("canvas").getContext("2d");
      if (pen === null) throw new Error("no canvas");
      const style = getComputedStyle(node);
      pen.font = `${style.fontSize} ${style.fontFamily}`;
      const { actualBoundingBoxAscent, actualBoundingBoxDescent } = pen.measureText(node.textContent);
      return [actualBoundingBoxAscent + actualBoundingBoxDescent, node.clientHeight];
    });
    expect(room, `${yes} is ${ink} px high`).toBeGreaterThan((ink ?? 0) + 4);
  }
});
