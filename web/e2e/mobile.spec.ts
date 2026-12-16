import { devices, expect, test } from "@playwright/test";
import {
  answers,
  ask,
  callout,
  composer,
  noteSheet,
  open,
  openBrain,
  unique,
  userMessages,
  writeNote,
  modelPicker,
} from "./helpers";

// A phone: one column, the conversations behind a button in the top bar, and the brain with touch.
test.use({ ...devices["Pixel 7"], reducedMotion: "reduce" });

/** Nothing may stick out of the screen sideways. */
async function expectNoSidewaysScroll(page: import("@playwright/test").Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
}

test("a chat on a phone: send a message, open the conversations, start a new one", async ({ page }) => {
  await open(page);
  await expectNoSidewaysScroll(page);
  await expect(page.getByRole("navigation", { name: "Conversations" })).toBeHidden();

  const text = `from the phone ${unique()}`;
  await ask(page, text);
  await expect(answers(page).last()).toHaveText(`Echo from scripted-1: ${text}`);
  await expect(page.locator(".topbar .title")).toHaveText(text);
  await expectNoSidewaysScroll(page);

  // The conversations open over the chat and close again when one is picked.
  const toggle = page.getByRole("button", { name: "Threads" });
  await toggle.click();
  await expect(page.getByRole("button", { name: "Close" })).toHaveAttribute("aria-expanded", "true");
  const list = page.getByRole("navigation", { name: "Conversations" });
  await expect(list.locator(".thread.active .thread-title")).toContainText(text);
  await expect(page.getByRole("button", { name: "Accounts" })).toBeVisible();
  await page.getByRole("button", { name: "New chat", exact: true }).click();
  await expect(list).toBeHidden();
  await expect(userMessages(page)).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Standard" })).toBeVisible();

  await page.getByRole("button", { name: "Threads" }).click();
  await list.locator(".thread-title").filter({ hasText: text }).click();
  await expect(list).toBeHidden();
  await expect(userMessages(page)).toHaveText([text]);
});

test("the settings are within reach on a phone", async ({ page }) => {
  await open(page);
  await expect(modelPicker(page)).toBeVisible();
  await page.locator(".access-button").click();
  const panel = page.getByRole("dialog", { name: "Access" });
  await expect(panel).toBeVisible();
  const box = (await panel.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(page.viewportSize()!.width);
  await panel.getByRole("radio", { name: /^Read only/ }).click();
  await expect(page.locator(".access-button")).toContainText("Read only");
});

test("the brain on a phone: find a note, select it, read it, go back to the chat", async ({ page }) => {
  await open(page);
  const word = unique();
  await writeNote(page, {
    path: `topics/phone-${word}.md`,
    title: `Phone note ${word}`,
    summary: `Written for the phone test ${word}.`,
    body: `Read on a small screen (${word}).`,
  });
  await openBrain(page);
  await expectNoSidewaysScroll(page);
  await expect(composer(page)).toHaveCount(0);

  await page.getByLabel("Search notes").fill(word);
  await page
    .locator(".hud-results")
    .getByRole("button", { name: `Phone note ${word}` })
    .tap();
  await expect(callout(page).locator(".hud-display")).toHaveText(`Phone note ${word}`);
  const title = (await callout(page).boundingBox())!;
  expect(title.x + title.width).toBeLessThanOrEqual(page.viewportSize()!.width);

  await callout(page).getByRole("button", { name: "→ Open note" }).tap();
  await expect(noteSheet(page).locator(".hud-body")).toContainText(`Read on a small screen (${word}).`);
  await noteSheet(page).getByRole("button", { name: "← To map" }).tap();
  await expect(noteSheet(page)).toHaveCount(0);

  // Zooming works without a wheel.
  await page.getByRole("button", { name: "Zoom in" }).tap();
  await page.getByRole("button", { name: "Fit" }).tap();

  await page.getByRole("navigation", { name: "Views" }).getByRole("button", { name: "Chat" }).tap();
  await expect(composer(page)).toBeVisible();
});
