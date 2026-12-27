/* The start page, results, tests and settings, and what holds for every page. */

import type { Page } from "@playwright/test";
import { expect, test, type VisitorParcel } from "./world";

const headline = (page: Page) => page.getByRole("heading", { level: 1 });

/* ---------------------------------------------------------------- start page */

test("the start button works while the opening scene still plays", async ({ person }) => {
  const page = await person();
  await page.goto("/", { waitUntil: "commit" });
  await page.getByRole("button", { name: "Try it as the customer" }).click();
  await expect(page).toHaveURL(/\/try/, { timeout: 6_000 }); // the scene takes seven seconds
  // The next page has to be there too, not only its address.
  await expect(headline(page)).toHaveText(/^(Getting your parcel ready|You missed a delivery)/, { timeout: 2_000 });
});

/** The scene is a picture for the eyes only, so it has no roles. Its stamp tells where it is. */
const inked = (page: Page) =>
  page
    .locator("main svg", { hasText: "CHECKED" })
    .first()
    .evaluate((stamp) => Number(getComputedStyle(stamp).opacity));

test("the opening scene plays once, and again on request", async ({ person }) => {
  const page = await person();
  await page.goto("/");
  expect(await inked(page)).toBe(0);
  await expect.poll(() => inked(page), { timeout: 15_000 }).toBe(1);
  await page.getByRole("button", { name: "Play again" }).click();
  await expect.poll(() => inked(page), { intervals: [50] }).toBe(0);
  await expect.poll(() => inked(page), { timeout: 15_000 }).toBe(1);
});

test("with reduced motion the scene shows its end at once", async ({ person }) => {
  const page = await person();
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await expect(headline(page)).toBeVisible();
  expect(await inked(page)).toBe(1);
  await expect(page.getByRole("button", { name: "Play again" })).toBeHidden(); // nothing would move
});

test("the start page shows what happens when the courier fails", async ({ person }) => {
  const page = await person();
  await page.goto("/");
  const choices = page.getByRole("group", { name: "What the courier’s system does" });
  await choices.getByRole("button", { name: "Goes silent" }).click();
  await expect(page.getByText("“We could not confirm this yet. Our team is checking it.”")).toBeVisible();
  await expect(page.getByText("No clear answer")).toBeVisible();
  await choices.getByRole("button", { name: "Shows another day" }).click();
  await expect(page.getByRole("img", { name: /DIFFERENT/ })).toBeVisible();
});

/* ---------------------------------------------------------------- results, tests, settings */

type Metric = { value: number | null; available: boolean };

test("results: what nobody measures is unknown, never zero", async ({ person, outside }) => {
  const page = await person();
  await outside.visit(page);
  await page.goto("/results");
  await expect(headline(page)).toHaveText("0 of 5 parcels rescued.");
  const { metrics } = (await (await page.request.get("/api/desk/metrics")).json()) as {
    metrics: Record<string, Metric>;
  };
  const rows: [string, string][] = [
    ["Contacted", "contacted"],
    ["Contacted within 30 minutes", "contact_sla"],
    ["Replied", "replied"],
    ["Resolved", "resolved"],
    ["Rescued", "rescued"],
    ["Median time to resolve", "time_to_resolve"],
    ["Median time from first contact", "contact_to_resolve"],
    ["Median time to proven change", "time_to_write"],
    ["Delivered", "delivered"],
    ["Cost for each rescue", "cost"],
  ];
  const table = page.getByRole("table", { name: "All measures" });
  let missing = 0;
  for (const [name, key] of rows) {
    const metric = metrics[key];
    const cell = table
      .getByRole("row")
      .filter({ has: page.getByRole("rowheader", { name, exact: true }) })
      .getByRole("cell")
      .first();
    await expect(cell).toBeVisible();
    if (metric?.available && metric.value !== null) continue;
    missing += 1;
    await expect(cell).toHaveText(metric?.available ? /^N\/A/ : /^Unknown/);
  }
  expect(missing).toBeGreaterThan(0);
  await expect(page.getByRole("table", { name: "By reason" })).toBeVisible();
  await expect(page.getByRole("table", { name: "By language" })).toBeVisible();
  await expect(page.getByRole("table", { name: "Where every parcel is" })).toBeVisible();
});

test("results: a visitor sees only their own parcels", async ({ person, outside }) => {
  test.slow(); // ten parcels
  const { awb } = await outside.parcel();
  const [one, two] = [await person(), await person()];
  await outside.visit(one);
  await outside.visit(two);
  const seen: string[][] = [];
  for (const page of [one, two]) {
    await page.goto("/results");
    const bills = page.getByRole("table", { name: "Where every parcel is" }).getByRole("link");
    await expect(bills).toHaveCount(5);
    seen.push(await bills.evaluateAll((all) => all.map((each) => each.getAttribute("href") ?? "")));
    await expect(page.locator(`[aria-label*="${awb}"]`)).toHaveCount(0);
  }
  expect(seen[0]?.filter((each) => seen[1]?.includes(each))).toEqual([]);
});

test("tests: the last run as tables, or a sentence that there is none", async ({ person, outside }) => {
  const page = await person();
  await outside.visit(page);
  await page.goto("/tests");
  await expect(headline(page)).toHaveText("How well it reads customers");
  const { available } = (await (await page.request.get("/api/desk/tests")).json()) as {
    available: boolean;
  };
  if (available) {
    await expect(page.getByRole("table", { name: "By language" })).toBeVisible();
    await expect(page.getByRole("table", { name: "By outcome" })).toBeVisible();
  } else {
    await expect(page.getByText("The page stays empty until a real run is stored")).toBeVisible();
    await expect(page.getByRole("main")).not.toContainText(/\d/); // no number, also no zero
  }
});

test("settings: a change is stored and stays with its visitor", async ({ person, outside }) => {
  test.slow(); // ten parcels
  const [one, two] = [await person(), await person()];
  await outside.visit(one);
  await outside.visit(two);
  for (const page of [one, two]) {
    await page.goto("/settings");
    await expect(page.getByText("They change only your own parcels.")).toBeVisible();
    await expect(page.getByRole("table", { name: "What each brand allows" })).toBeVisible();
  }
  const automatic = (page: Page) => page.getByRole("switch", { name: "Automatic replies" });
  await expect(automatic(one)).toBeChecked();
  await automatic(one).click();
  await expect(one.getByText("Paused. No automatic messages or bookings.")).toBeVisible();
  for (const page of [one, two]) await page.reload();
  await expect(automatic(one)).not.toBeChecked();
  await expect(automatic(two)).toBeChecked();
});

test("settings: every kind of change says that it is saving, and then that it is saved", async ({ person, outside }) => {
  const page = await person();
  await outside.visit(page);
  await page.route("**/api/desk/settings", async (route) => {
    if (route.request().method() === "PATCH") await new Promise((later) => setTimeout(later, 400)); // long enough to be seen
    await route.continue();
  });
  await page.goto("/settings");
  const cue = page.getByRole("main").getByRole("status");
  const saves = async () => {
    await expect(cue).toHaveText("Saving…");
    await expect(cue).toHaveText("Saved");
    await expect(cue).toBeInViewport(); // also beside the last brand
  };
  const minutes = page.getByRole("spinbutton", { name: /^Remind after/ });
  const tick = page.getByRole("table", { name: "What each brand allows" }).getByRole("checkbox").last();
  await page.getByRole("switch", { name: "Automatic replies" }).click();
  await saves();
  await minutes.fill("45");
  await expect(cue).toHaveText("Press Enter to save"); // nothing is stored yet
  await minutes.press("Enter");
  await saves();
  await tick.click();
  await saves();
  await page.reload();
  await expect(minutes).toHaveValue("45");
  await expect(tick).not.toBeChecked();
});

/* ---------------------------------------------------------------- every page */

/** Every address of the app, with a parcel for each reason of a failed delivery. */
const everyPage = (parcels: VisitorParcel[], token: string): string[] => [
  ...["/", "/desk?tab=all", "/results", "/tests", "/settings", `/chat/${token}`],
  ...parcels.flatMap(({ case_id }) => [`/desk/${case_id}`, `/try/${case_id}`]),
];
const settled = async (page: Page, path: string) => {
  await page.goto(path);
  await expect(page.getByRole("heading").first()).toBeVisible();
  await expect(page.getByRole("status", { name: /^Loading/ })).toHaveCount(0);
  await expect(page.getByRole("region", { name: "The customer’s phone" }).and(page.locator("[aria-busy]"))).toHaveCount(0);
};

test("no page scrolls sideways", async ({ person, outside }, info) => {
  test.skip(info.project.name !== "desktop", "It sets every width itself.");
  test.slow(); // seventeen pages in seven widths
  const { token } = await outside.parcel();
  await outside.say(token, "Monday morning");
  const page = await person();
  const wide: string[] = [];
  for (const path of everyPage(await outside.visit(page), token)) {
    await page.setViewportSize({ width: 1440, height: 900 });
    await settled(page, path);
    for (const width of [320, 390, 820, 861, 1240, 1440, 1920]) {
      await page.setViewportSize({ width, height: 900 });
      const over = await page.evaluate(() =>
        [document.documentElement, document.querySelector("[data-scroll=page]")].some(
          (each) => each !== null && each.scrollWidth > each.clientWidth,
        ),
      );
      if (over) wide.push(`${path.replace(/[0-9a-f-]{36}/, "<id>").replace(token, "<link>")} at ${width}`);
    }
  }
  expect(wide).toEqual([]);
});

test("no page says a forbidden word", async ({ person, outside }) => {
  test.slow();
  const { token } = await outside.parcel();
  await outside.say(token, "I want to talk to a person");
  const page = await person();
  for (const path of everyPage(await outside.visit(page), token)) {
    await settled(page, path);
    // Closed parts too, and the words that only a screen reader says.
    const words = await page.evaluate(() => {
      for (const each of document.querySelectorAll("details")) each.open = true;
      const names = [...document.querySelectorAll("[aria-label], [title], [placeholder]")].flatMap(
        (each) => ["aria-label", "title", "placeholder"].map((name) => each.getAttribute(name) ?? ""),
      );
      return [document.title, document.body.innerText, ...names].join("\n");
    });
    expect(words, path).not.toMatch(/\b(TMS|NDRs?|demo|AI agent)\b/i);
  }
});
