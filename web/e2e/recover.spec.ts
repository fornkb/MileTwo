/* What a page does when an answer is missing, broken or out of date. Nothing may stay blank,
   and nothing may stay old without saying so. */

import type { Page } from "@playwright/test";
import { expect, test } from "./world";

const headline = (page: Page) => page.getByRole("heading", { level: 1 });
const behind = (page: Page) => page.getByText("No connection. This is what we knew at");
const row = (page: Page, awb: string) => page.getByRole("link").filter({ hasText: awb });
const REFUSED = /Failed to load resource/;

test("a page whose code does not arrive says so and can be loaded again", async ({ person, expected }) => {
  expected.push(REFUSED, /TypeError|dynamically imported module/);
  const page = await person();
  await page.route(/assets\/TestsPage-.*\.js/, (route) => route.abort());
  await page.goto("/tests");
  await expect(headline(page)).toHaveText("This page did not load");
  await page.unroute(/assets\/TestsPage-.*\.js/);
  await page.getByRole("button", { name: "Load it again" }).click();
  await expect(headline(page)).toHaveText(/./);
  await expect(headline(page)).not.toHaveText("This page did not load");
});

test("an answer that is cut off is told, and the desk heals by itself", async ({ agent, outside }) => {
  const parcel = await outside.parcel();
  const page = await agent("agent-one");
  await page.goto("/desk?tab=all");
  await expect(row(page, parcel.awb)).toBeVisible();
  await page.route("**/api/desk/cases?*", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: '{"cases": [' }),
  );
  await outside.say(parcel.token, "I want to talk to a person"); // the feed asks for the list
  await expect(behind(page)).toBeVisible();
  await expect(row(page, parcel.awb)).toBeVisible(); // what we knew stays on the screen
  await page.unroute("**/api/desk/cases?*");
  await expect(behind(page)).toHaveCount(0);
  await expect(row(page, parcel.awb)).toContainText("Asks for a person.");
});

test("a case whose news could not be read is read again", async ({ agent, outside, expected }) => {
  expected.push(REFUSED);
  const { case_id, token } = await outside.parcel();
  const page = await agent("agent-one");
  await page.goto(`/desk/${case_id}`);
  const talk = page.getByRole("region", { name: "Conversation" });
  await expect(talk).toBeVisible();
  const address = `**/api/desk/cases/${case_id}`;
  await page.route(address, (route) =>
    route.fulfill({ status: 503, json: { error: { code: "unavailable", message: "" } } }),
  );
  await outside.say(token, "Kab aayega mera parcel?");
  await expect(behind(page)).toBeVisible();
  await page.unroute(address);
  await expect(talk.getByText("Kab aayega mera parcel?")).toBeVisible();
  await expect(behind(page)).toHaveCount(0);
});

test("somebody else signs in with the same browser", async ({ person, outside, baseURL }) => {
  const { awb } = await outside.parcel();
  const page = await person();
  const [mine] = await outside.visit(page);
  if (mine === undefined) throw new Error("the visitor has no parcel");
  await page.goto("/desk?tab=all");
  await expect(row(page, mine.awb)).toBeVisible();
  // Another tab signs in. This page still shows the parcels of the visitor.
  const reply = await page.request.post("/api/staff/session", {
    data: { name: "agent-one", code: "code-of-agent-one-abcdefghijkl" },
    headers: { Origin: baseURL ?? "" },
  });
  expect(reply.status()).toBe(201);
  await expect(row(page, awb)).toBeVisible({ timeout: 15_000 });
  await expect(row(page, mine.awb)).toHaveCount(0);
});

test("two people change the same brand, and both changes stay", async ({ agent, outside }) => {
  const brand = `Shop ${crypto.randomUUID().slice(0, 6)}`;
  await outside.parcel({ brand });
  const [one, two] = [await agent("agent-one"), await agent("agent-two")];
  const tick = (page: Page, name: string) =>
    page.getByRole("row").filter({ hasText: brand }).getByRole("checkbox", { name });
  for (const page of [one, two]) {
    await page.goto("/settings");
    await expect(tick(page, "Return")).toBeChecked();
  }
  await tick(one, "Return").click();
  await tick(two, "Tamil").click();
  for (const page of [one, two]) {
    await expect(tick(page, "Return")).not.toBeChecked(); // without loading the page again
    await expect(tick(page, "Tamil")).not.toBeChecked();
    await page.reload();
    await expect(tick(page, "Return")).not.toBeChecked();
    await expect(tick(page, "Tamil")).not.toBeChecked();
  }
});

test("when the courier is silent, a new visitor hears that we keep trying", async ({ person, outside }) => {
  await outside.wait(62);
  await outside.outage("error_before");
  const page = await person();
  await page.goto("/try");
  await expect(page.getByText("The courier’s test system did not answer. We keep trying.")).toBeVisible({ timeout: 25_000 });
  await page.goto("/desk");
  await expect(page.getByRole("heading", { name: "Your parcels are on their way" })).toBeVisible();
  await expect(page.getByText("We keep trying.")).toBeVisible();
  await outside.outage(null);
  await outside.wait(121);
  await expect(page.getByText("without help").first()).toBeVisible({ timeout: 25_000 });
});
