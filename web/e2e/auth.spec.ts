import { expect, test } from "@playwright/test";
import { composer, open, send, TOKEN } from "./helpers";

test("asks for the access token and opens the brain with it", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "sumiq-brain" })).toBeVisible();
  await expect(page.getByText("Enter the access token (BRAIN_TOKEN) to open your brain.")).toBeVisible();
  await expect(page.getByRole("button", { name: "New chat", exact: true })).toHaveCount(0);

  await page.getByPlaceholder("Token").fill(TOKEN);
  await page.getByRole("button", { name: "Open" }).click();
  await expect(page.getByRole("button", { name: "New chat", exact: true })).toBeVisible();
  await expect(composer(page)).toBeVisible();

  // The token is remembered: a reload goes straight to the chat.
  await page.reload();
  await expect(page.getByRole("button", { name: "New chat", exact: true })).toBeVisible();
  await expect(page.getByPlaceholder("Token")).toHaveCount(0);
});

test("a wrong token stays on the sign-in screen until the right one is entered", async ({ page }) => {
  await page.goto("/");
  await page.getByPlaceholder("Token").fill("not-the-token");
  await page.getByPlaceholder("Token").press("Enter");
  await expect(page.getByPlaceholder("Token")).toBeVisible();
  await expect(page.getByRole("button", { name: "New chat", exact: true })).toHaveCount(0);

  await page.getByPlaceholder("Token").fill(`  ${TOKEN}  `); // pasted with spaces around it
  await page.getByRole("button", { name: "Open" }).click();
  await expect(page.getByRole("button", { name: "New chat", exact: true })).toBeVisible();
});

test("the token field is one a password manager can fill", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByPlaceholder("Token")).toHaveAttribute("type", "password");
  await expect(page.getByPlaceholder("Token")).toHaveAttribute("autocomplete", "current-password");
  await expect(page.locator('input[name="username"]')).toHaveValue("ai-brain");
});

test("a token that stops working leads back to the sign-in screen", async ({ page }) => {
  await open(page);
  await page.evaluate(() => localStorage.setItem("ai-brain-token", "revoked"));
  await send(page, "is anyone there?");
  await expect(page.getByPlaceholder("Token")).toBeVisible();
  await expect(page.getByRole("button", { name: "New chat", exact: true })).toHaveCount(0);
});

test("the API refuses requests without the token; only the health check is open", async ({ request }) => {
  expect((await request.get("/api/health")).status()).toBe(200);
  for (const path of [
    "/api/threads",
    "/api/recipes",
    "/api/providers",
    "/api/accounts",
    "/api/approvals",
    "/api/graph",
  ]) {
    expect((await request.get(path)).status(), path).toBe(401);
    expect((await request.get(path, { headers: { Authorization: "Bearer wrong" } })).status(), path).toBe(401);
    expect((await request.get(path, { headers: { Authorization: `Bearer ${TOKEN}` } })).status(), path).toBe(200);
  }
  expect((await request.post("/api/threads", { data: { recipe: "standard" } })).status()).toBe(401);
});

test("pages and API answers carry the security headers", async ({ request }) => {
  for (const path of ["/", "/api/health"]) {
    const headers = (await request.get(path)).headers();
    expect(headers["content-security-policy"], path).toContain("default-src 'self'");
    expect(headers["content-security-policy"], path).toContain("frame-ancestors 'none'");
    expect(headers["x-frame-options"], path).toBe("DENY");
    expect(headers["x-content-type-options"], path).toBe("nosniff");
    expect(headers["referrer-policy"], path).toBe("no-referrer");
  }
});

test("the page loads without script or content-security-policy errors", async ({ page }) => {
  const problems: string[] = [];
  page.on("pageerror", (e) => problems.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(m.text());
  });
  await open(page);
  expect(problems).toEqual([]);
});
