import { expect, test } from "@playwright/test";
import { expectNoViolations, open } from "./helpers";

test.use({ reducedMotion: "reduce" });

test("the guided tour walks through chat, Agents & MCP, Settings, 3D brain map, and folders cleanly", async ({
  page,
}) => {
  await open(page);

  await page.getByRole("button", { name: /Take a 1-minute guided tour/i }).click();
  const dialog = page.getByRole("dialog", { name: /Guided tour:/i });
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText("1 / 11");

  // Steps 2..5: Composer, Controls, Save, Accounts
  for (const n of [2, 3, 4, 5]) {
    await dialog.getByRole("button", { name: "Next →" }).click();
    await expect(dialog).toContainText(`${n} / 11`);
    await expect(page.locator(".tour-spot")).toBeVisible();
  }

  // Step 6: opens Agents & MCP on MCP Servers tab (both inbound connect guide + outbound servers)
  await dialog.getByRole("button", { name: "Next →" }).click();
  await expect(dialog).toContainText("6 / 11");
  await expect(page.getByRole("heading", { name: "Agents & MCP" })).toBeVisible();
  await expect(page.getByText("Connect your apps to sumiq-brain")).toBeVisible();
  await expect(page.getByRole("button", { name: "+ Add server" })).toBeVisible();

  // Step 7: switches Agents & MCP to Agents tab
  await dialog.getByRole("button", { name: "Next →" }).click();
  await expect(dialog).toContainText("7 / 11");
  await expect(page.getByRole("button", { name: "New agent" })).toBeVisible();

  // Step 8: opens Settings on Platform tab
  await dialog.getByRole("button", { name: "Next →" }).click();
  await expect(dialog).toContainText("8 / 11");
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Privacy (local-only paths)" })).toBeVisible();

  // Step 9: switches Settings to Bulk import tab
  await dialog.getByRole("button", { name: "Next →" }).click();
  await expect(dialog).toContainText("9 / 11");
  await expect(page.getByLabel("Folder to import")).toBeVisible();

  // Step 10: closes Settings and opens 3D Brain Map
  await dialog.getByRole("button", { name: "Next →" }).click();
  await expect(dialog).toContainText("10 / 11");
  await expect(page.locator(".hud-scene")).toBeVisible();

  // Step 11: switches to Folders 3-pane workspace
  await dialog.getByRole("button", { name: "Next →" }).click();
  await expect(dialog).toContainText("11 / 11");
  await expect(page.locator(".br-shell")).toBeVisible();

  // Back returns to 3D Map
  await dialog.getByRole("button", { name: "Back" }).click();
  await expect(dialog).toContainText("10 / 11");
  await expect(page.locator(".hud-scene")).toBeVisible();

  // Finish tour
  await dialog.getByRole("button", { name: "Next →" }).click();
  await dialog.getByRole("button", { name: "Done" }).click();
  await expect(dialog).toHaveCount(0);

  // Collapsible index in Brain 3D map
  await page.getByRole("button", { name: "3D Map" }).click();
  const collapse = page.getByRole("button", { name: "Collapse index" });
  await expect(collapse).toHaveAttribute("aria-expanded", "true");
  await collapse.click();
  await expect(page.getByRole("button", { name: "Expand index" })).toHaveAttribute("aria-expanded", "false");
  await expect(page.locator(".hud-index .hud-item")).toHaveCount(0);
  await page.getByRole("button", { name: "Expand index" }).click();
  await expect(page.locator(".hud-index .hud-item").first()).toBeVisible();
});

for (const colorScheme of ["light", "dark"] as const) {
  test(`the guided tour has no accessibility violations in ${colorScheme} mode`, async ({ browser }) => {
    const context = await browser.newContext({ colorScheme });
    const page = await context.newPage();
    await open(page);
    await page.getByRole("button", { name: "Start guided tour" }).click();
    await expect(page.getByRole("dialog", { name: /Guided tour:/i })).toBeVisible();
    await expectNoViolations(page);
    // Advance to Agents & MCP live modal step and check accessibility there too
    for (let i = 0; i < 5; i++) await page.getByRole("button", { name: "Next →" }).click();
    await expect(page.getByRole("heading", { name: "Agents & MCP" })).toBeVisible();
    await expectNoViolations(page);
    await context.close();
  });
}
