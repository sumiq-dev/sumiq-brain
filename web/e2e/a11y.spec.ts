import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import {
  approvalCard,
  ask,
  chooseRecipe,
  composer,
  finished,
  open,
  openAccess,
  openAccounts,
  send,
  toolCard,
  toolMessage,
  unique,
  userMessages,
} from "./helpers";

/** Fails with the list of WCAG 2 A/AA problems axe finds on the page as it is now. */
async function expectNoViolations(page: Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  const found = results.violations.map(
    (v) => `${v.id}: ${v.help} (${v.nodes.map((n) => `${n.target.join(" ")}: ${n.failureSummary}`).join("; ")})`,
  );
  expect(found).toEqual([]);
}

for (const colorScheme of ["light", "dark"] as const) {
  test.describe(`${colorScheme} mode`, () => {
    test.use({ colorScheme });

    test("the sign-in screen has no accessibility violations", async ({ page }) => {
      await page.goto("/");
      await expect(page.getByPlaceholder("Token")).toBeVisible();
      await expectNoViolations(page);
    });

    test("an empty chat and its access panel have no accessibility violations", async ({ page }) => {
      await open(page);
      await expectNoViolations(page);
      await openAccess(page);
      await expectNoViolations(page);
    });

    test("a conversation with tools, an approval and an error has no accessibility violations", async ({ page }) => {
      await open(page);
      await chooseRecipe(page, "coder");
      await ask(page, "!markdown");
      await ask(page, toolMessage("fs_read", { path: "readme.txt" }));
      await toolCard(page, "Read file").getByRole("button").click();
      await ask(page, "!fail");
      await send(page, toolMessage("fs_write", { path: `a11y-${unique()}.txt`, content: "x" }));
      await expect(approvalCard(page)).toContainText("Approval needed");
      await expectNoViolations(page);

      await approvalCard(page).getByRole("button", { name: "Deny" }).click();
      await finished(page);
      await expectNoViolations(page);
    });

    test("the accounts dialog has no accessibility violations", async ({ page }) => {
      await open(page);
      const dialog = await openAccounts(page);
      await expect(dialog.locator("section.account")).toHaveCount(2);
      await expectNoViolations(page);
    });
  });
}

test("a chat can be held with the keyboard alone", async ({ page }) => {
  await open(page);
  const text = `keyboard only ${unique()}`;
  await composer(page).focus();
  await page.keyboard.type(text);
  await page.keyboard.press("Enter");
  await expect(userMessages(page)).toHaveText([text]);
  await finished(page);

  // The controls under the message box come next in the tab order.
  await composer(page).focus();
  await page.keyboard.press("Tab");
  await expect(page.getByLabel("Model")).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.locator(".access-button")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog", { name: "Access" })).toBeVisible();

  // A conversation in the list can be opened and deleted without a mouse.
  const thread = page.locator(".thread").filter({ hasText: text });
  await thread.locator(".thread-title").focus();
  await page.keyboard.press("Tab");
  await expect(thread.getByRole("button", { name: "Delete conversation" })).toBeFocused();
  page.once("dialog", (dialog) => void dialog.accept());
  await page.keyboard.press("Enter");
  await expect(thread).toHaveCount(0);
});
