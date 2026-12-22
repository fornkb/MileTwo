import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import { StatusPage } from "./StatusPage";
import { loadStatus } from "./status";

const replies = (codes: Record<string, number>) => (path: string) =>
  Promise.resolve(Response.json({ display_name: "Example" }, { status: codes[path] ?? 200 }));

test("reports a ready service", async () => {
  expect(await loadStatus(replies({}))).toEqual({
    name: "Example",
    process: "responding",
    service: "ready",
  });
});

test("separates a live process from an unavailable database", async () => {
  const status = await loadStatus(replies({ "/readyz": 503 }));
  expect(status.process).toBe("responding");
  expect(status.service).toBe("not ready");
});

test("survives a network failure", async () => {
  const status = await loadStatus(() => Promise.reject(new TypeError("offline")));
  expect(status).toEqual({ name: "Service", process: "not responding", service: "not ready" });
});

test("renders plain markup with no styling hooks", async () => {
  const html = renderToStaticMarkup(<StatusPage status={await loadStatus(replies({}))} />);
  expect(html).toContain("<h1>Example status</h1>");
  expect(html).not.toMatch(/class=|style=/);
});
