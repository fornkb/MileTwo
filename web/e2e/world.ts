/* What every browser test starts from: one server for each worker, the world outside, and people.
   Every page also proves two things by itself: no error in the console, and no request to
   another server. */

import { test as base, expect, type APIRequestContext, type Page } from "@playwright/test";
import { loadEnv } from "vite";

const FIRST_PORT = Number(loadEnv("test", ".", "E2E").E2E_PORT ?? 8201);

export type Parcel = { awb: string; case_id: string; conversation_id: string; token: string };
export type VisitorParcel = { awb: string; case_id: string; conversation_id: string; reason: string };
type CourierRecord = {
  bookings: number;
  next_attempt: { date: string; slot: string } | null;
  opted_out: boolean;
  status: string;
};

/** Made up, and only for the test server. */
const STAFF = {
  "agent-one": "code-of-agent-one-abcdefghijkl",
  "agent-two": "code-of-agent-two-abcdefghijkl",
};

/** What a customer's phone gets from the server. Only the parts that a test looks at. */
type Phone = {
  last_seq: number;
  offer_id: string | null;
  opted_out: boolean;
  proof: { booking: { tries: number } };
  messages: { sender: "customer" | "assistant" | "person"; text: string }[];
};

export class Outside {
  constructor(
    private readonly ask: APIRequestContext,
    private readonly url: string,
  ) {}

  private async post<T>(path: string, data: unknown): Promise<T> {
    const reply = await this.ask.post(this.url + path, { data });
    expect(reply.ok(), `${path} answered ${reply.status()}`).toBe(true);
    return (await reply.json()) as T;
  }

  /** We may ask the courier 28 times in a minute, and a new parcel needs several calls. So each
      one starts with a fresh minute, as if the parcels of a test came one after the other. After
      a jump of the clock the server's worker needs up to ten real seconds to go on. Two jumps
      in a row took 24 seconds on a quiet machine, so the wait below is longer. */
  private freshMinute() {
    return this.wait(62);
  }

  /** Opens the customer's side for somebody new, and waits for all five of their parcels. */
  async visit(page: Page): Promise<VisitorParcel[]> {
    await this.freshMinute();
    await page.goto("/try");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(
      "You missed a delivery. Pick a new day.",
      { timeout: 40_000 },
    );
    let parcels: VisitorParcel[] = [];
    await expect
      .poll(async () => {
        const reply = await page.request.get("/api/desk/cases?tab=all");
        parcels = ((await reply.json()) as { cases: VisitorParcel[] }).cases;
        return parcels.filter((each) => each.conversation_id !== null).length;
      })
      .toBe(5);
    return parcels;
  }

  /** A failed delivery that the staff see. Its customer has got our first message. */
  async parcel(
    more: Partial<Record<"reason" | "language" | "brand" | "city" | "phone", string>> & {
      attempt?: number;
    } = {},
  ): Promise<Parcel> {
    await this.freshMinute();
    return this.post("/staff-parcel", more);
  }

  /** The next calls to the courier go wrong like this. null lets one through. */
  faults(faults: (string | null)[], action?: string, kind: "write" | "read" = "write") {
    return this.post("/faults", { faults, kind, action: action ?? null });
  }

  outage(fault: string | null) {
    return this.post("/outage", { fault });
  }

  /** Somebody else changed the courier's record. */
  change(awb: string, what: Record<string, unknown>) {
    return this.post(`/courier/${awb}`, what);
  }

  failAgain(awb: string) {
    return this.post(`/fail-again/${awb}`, {});
  }

  /** Time passes for the server and the courier, not for the browser. */
  wait(seconds: number) {
    return this.post("/clock", { seconds });
  }

  link(conversationId: string): Promise<{ token: string }> {
    return this.post(`/link/${conversationId}`, {});
  }

  /** The app itself listens one port below its control. */
  private get app(): string {
    const { protocol, hostname, port } = new URL(this.url);
    return `${protocol}//${hostname}:${Number(port) - 1}`;
  }

  async phone(token: string): Promise<Phone> {
    const reply = await this.ask.get(`${this.app}/api/chat/${token}`);
    expect(reply.ok(), `the chat answered ${reply.status()}`).toBe(true);
    return (await reply.json()) as Phone;
  }

  /** The customer writes on another phone, so the page under test only gets the news. */
  async say(token: string, what: string | { button: "yes" | "no" | "stop" }): Promise<Phone> {
    const { last_seq, offer_id } = await this.phone(token);
    const words = typeof what === "string" ? { text: what } : { ...what, offer_id };
    const reply = await this.ask.post(`${this.app}/api/chat/${token}/messages`, {
      data: { client_id: crypto.randomUUID(), after: last_seq, ...words },
      headers: { Origin: this.app },
    });
    // 503 is the honest answer while the courier says nothing clear. The message is stored.
    expect([200, 503]).toContain(reply.status());
    return this.phone(token);
  }

  /** The server's time. */
  async now(): Promise<number> {
    return Date.parse((await this.post<{ now: string }>("/clock", { seconds: 0 })).now);
  }

  async record(awb: string): Promise<CourierRecord> {
    const reply = await this.ask.get(`${this.url}/courier/${awb}`);
    expect(reply.ok()).toBe(true);
    return (await reply.json()) as CourierRecord;
  }
}

type People = {
  /** A new person: own cookies, own storage, nothing shared with anybody. */
  person: () => Promise<Page>;
  /** A new person who has signed in at the desk. */
  agent: (name: keyof typeof STAFF) => Promise<Page>;
  outside: Outside;
  /** Console lines that a test causes on purpose, such as a refused request. */
  expected: RegExp[];
};

function watch(page: Page, home: string, problems: string[]) {
  page.on("console", (line) => {
    // The first question of every page is "is anybody signed in?", and 401 is the answer no.
    const nobody = line.location().url.endsWith("/api/session") && line.text().includes("401");
    if (line.type() === "error" && !nobody) problems.push(line.text().slice(0, 300));
  });
  page.on("pageerror", (error) => problems.push(String(error)));
  page.on("request", (request) => {
    const to = new URL(request.url());
    if (to.protocol.startsWith("http") && to.origin !== home) problems.push(`foreign: ${to.origin}`);
  });
}

/** Runs in the page. The server lives on a fixed day, so the browser has to live on it too. */
function sameDay(ahead: number) {
  const Real = Date;
  globalThis.Date = class extends Real {
    constructor(...given: unknown[]) {
      if (given.length === 0) super(Real.now() + ahead);
      else super(...(given as [number]));
    }
    static override now = () => Real.now() + ahead;
  } as DateConstructor;
}

export const test = base.extend<People>({
  baseURL: async ({}, use, info) => {
    await use(`http://127.0.0.1:${FIRST_PORT + 10 * info.parallelIndex}`);
  },
  outside: async ({ playwright }, use, info) => {
    const ask = await playwright.request.newContext();
    const outside = new Outside(ask, `http://127.0.0.1:${FIRST_PORT + 10 * info.parallelIndex + 1}`);
    await use(outside);
    await outside.outage(null); // also when the test failed in the middle of one
    await ask.dispose();
  },
  expected: async ({}, use) => {
    await use([]);
  },
  person: async ({ browser, baseURL, expected, outside }, use) => {
    const problems: string[] = [];
    const pages: Page[] = [];
    await use(async () => {
      const context = await browser.newContext(); // size and address as set above
      await context.addInitScript(sameDay, (await outside.now()) - Date.now());
      const page = await context.newPage();
      watch(page, baseURL ?? "", problems);
      pages.push(page);
      return page;
    });
    for (const page of pages) await page.context().close();
    expect(problems.filter((each) => !expected.some((known) => known.test(each)))).toEqual([]);
  },
  agent: async ({ person, baseURL }, use) => {
    await use(async (name) => {
      const page = await person();
      const reply = await page.request.post("/api/staff/session", {
        data: { name, code: STAFF[name] },
        headers: { Origin: baseURL ?? "" },
      });
      expect(reply.status()).toBe(201);
      return page;
    });
  },
});

export { expect };
