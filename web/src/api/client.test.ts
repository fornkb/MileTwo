import { afterEach, expect, it, vi } from "vitest";
import { ApiFailure, get, post, setCsrf } from "./client";

afterEach(() => vi.unstubAllGlobals());

const answers = (...replies: (() => Response)[]) => {
  const asked = vi.fn((): Promise<Response> => {
    const next = replies.shift();
    return next === undefined ? Promise.reject(new Error("not expected")) : Promise.resolve(next());
  });
  vi.stubGlobal("fetch", asked);
  return asked;
};
const json = (status: number, body: unknown) => () => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const failed = (work: Promise<unknown>) => work.then(() => null, (error: unknown) => error);

it("treats a cut-off answer like no answer", async () => {
  answers(() => new Response('{"cases": [', { status: 200 }));
  const error = await failed(get("/api/desk/queue"));
  expect(error).toBeInstanceOf(ApiFailure);
  expect(error).toMatchObject({ status: 0, offline: true, passing: true });
});

it("treats a page of somebody in between like no answer", async () => {
  answers(() => new Response("<html>Sign in to the network</html>", { status: 200 }));
  expect(await failed(get("/api/desk/queue"))).toMatchObject({ offline: true });
});

it("does not repeat a click for somebody else who entered meanwhile", async () => {
  setCsrf("old", () => Promise.reject(new ApiFailure(409, "other_session", "")));
  const asked = answers(json(403, { error: { code: "csrf", message: "" } }));
  expect(await failed(post("/api/desk/cases/1/take"))).toMatchObject({ code: "other_session" });
  expect(asked).toHaveBeenCalledTimes(1);
});
