import { expect, test } from "@playwright/test";
import { expectNoViolations, open } from "./helpers";

test.use({ reducedMotion: "reduce" });

test("the guided tour walks through chat, 3D brain map, and folders cleanly", async ({ page }) => {
  await open(page);

  await page.getByRole("button", { name: /Take a 1-minute guided tour/i }).click();
  const dialog = page.getByRole("dialog", { name: /Guided tour:/i });
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText("1 / 8");

  // Step 2: Composer spotlight
  await dialog.getByRole("button", { name: "Next →" }).click();
  await expect(dialog).toContainText("2 / 8");
  await expect(page.locator(".tour-spot")).toBeVisible();

  // Step 3 -> 4 -> 5 -> 6 (switches into 3D Brain Map)
  for (const n of [3, 4, 5, 6]) {
    await dialog.getByRole("button", { name: "Next →" }).click();
    await expect(dialog).toContainText(`${n} / 8`);
  }
  await expect(page.locator(".hud-scene")).toBeVisible();

  // Step 7: switches into Folders 3-pane browser
  await dialog.getByRole("button", { name: "Next →" }).click();
  await expect(dialog).toContainText("7 / 8");
  await expect(page.locator(".br-shell")).toBeVisible();

  // Back returns to 3D Map
  await dialog.getByRole("button", { name: "Back" }).click();
  await expect(dialog).toContainText("6 / 8");
  await expect(page.locator(".hud-scene")).toBeVisible();

  // Finish tour
  await dialog.getByRole("button", { name: "Next →" }).click();
  await dialog.getByRole("button", { name: "Next →" }).click();
  await expect(dialog).toContainText("8 / 8");
  await dialog.getByRole("button", { name: "Done" }).click();
  await expect(dialog).toHaveCount(0);

  // Re-open via sidebar ? trigger and exit with Escape
  await page.getByRole("button", { name: "Start guided tour" }).click();
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);

  // Collapsible index in Brain 3D map
  await page.getByRole("navigation", { name: "Views" }).getByRole("button", { name: "Brain" }).click();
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
    await page.getByRole("button", { name: "Next →" }).click();
    await expect(page.locator(".tour-spot")).toBeVisible();
    await expectNoViolations(page);
    await context.close();
  });
}
