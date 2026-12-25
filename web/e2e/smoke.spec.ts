import { expect, test } from "./world";

test("every address opens a page, without an error and without a foreign request", async ({
  person,
}) => {
  const page = await person();
  for (const path of ["/", "/desk", "/try", "/results", "/tests", "/settings"]) {
    const reply = await page.goto(path);
    expect(reply?.status()).toBe(200);
    expect(reply?.headers()["content-security-policy"]).toContain("default-src 'self'");
    await expect(page.locator("#root")).not.toBeEmpty();
  }
});
