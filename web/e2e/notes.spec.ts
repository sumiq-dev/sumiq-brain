import { expect, test, type Page } from "@playwright/test";
import { answers, ask, expectNoViolations, noteSheet, open, unique, userMessages, writeNote } from "./helpers";

// Notes named in the chat open beside the conversation: from an answer, from another note, and from the
// list of notes a saved conversation was filed into.

const panel = (page: Page) => page.getByRole("complementary", { name: "Note" });
const chip = (page: Page, name: string) => answers(page).last().getByRole("button", { name, exact: true });

/** Two notes: a topic that links to a person. */
async function twoNotes(page: Page) {
  const word = unique();
  const person = { path: `people/mia-${word}.md`, title: `Mia ${word}`, summary: "Designer.", body: "Draws." };
  const topic = {
    path: `topics/pity-${word}.md`,
    title: `Pity ${word}`,
    summary: `Hard pity, run ${word}.`,
    body: `Hard pity is **90 pulls**. Asked by [[mia-${word}]].`,
  };
  await writeNote(page, person);
  await writeNote(page, topic);
  return { word, person, topic };
}

test("a note named in an answer opens beside the conversation", async ({ page }) => {
  await open(page);
  const { word, person, topic } = await twoNotes(page);
  await expect(panel(page)).toHaveCount(0);
  await ask(page, `see [[pity-${word}]] and [[nowhere-${word}]]`);

  await chip(page, `pity-${word}`).click();
  await expect(panel(page).getByRole("heading", { name: topic.title })).toBeVisible();
  await expect(panel(page)).toContainText(topic.summary);
  await expect(panel(page).locator(".note-panel-path")).toHaveText(topic.path);
  await expect(panel(page).locator(".markdown strong")).toHaveText("90 pulls");
  await expect(userMessages(page).last()).toBeVisible(); // the conversation stays where it is
  await expect(panel(page).getByRole("button", { name: "← Back" })).toHaveCount(0);
  await expectNoViolations(page);

  // A link in the note goes on to the next note, and back again.
  await panel(page)
    .getByRole("button", { name: `mia-${word}`, exact: true })
    .click();
  await expect(panel(page).getByRole("heading", { name: person.title })).toBeVisible();
  await panel(page).getByRole("button", { name: "← Back" }).click();
  await expect(panel(page).getByRole("heading", { name: topic.title })).toBeVisible();

  // The address remembers the open note.
  expect(new URL(page.url()).searchParams.get("note")).toBe(`pity-${word}`);
  await page.reload();
  await expect(panel(page).getByRole("heading", { name: topic.title })).toBeVisible();

  await panel(page).getByRole("button", { name: "Close note" }).click();
  await expect(panel(page)).toHaveCount(0);
  expect(new URL(page.url()).searchParams.get("note")).toBeNull();
});

test("a link to a note that isn't in the brain says so", async ({ page }) => {
  await open(page);
  const word = unique();
  await ask(page, `see [[nowhere-${word}]]`);
  await chip(page, `nowhere-${word}`).click();
  await expect(panel(page).getByRole("heading", { name: `nowhere-${word}` })).toBeVisible();
  await expect(panel(page)).toContainText("There is no note with this name in the brain.");
  await expect(panel(page).getByRole("button", { name: "Show on map" })).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(panel(page)).toHaveCount(0);
});

test("an open note can be shown on the brain map, and links there lead on", async ({ page }) => {
  await open(page);
  const { word, person, topic } = await twoNotes(page);
  await ask(page, `see [[pity-${word}]]`);
  await chip(page, `pity-${word}`).click();
  await panel(page).getByRole("button", { name: "Show on map" }).click();

  const sheet = noteSheet(page);
  await expect(sheet.getByRole("heading", { name: topic.title })).toBeVisible();
  await expect(sheet.locator(".hud-facts dd").first()).toHaveText(topic.path);
  await sheet
    .locator(".hud-body")
    .getByRole("button", { name: `mia-${word}`, exact: true })
    .click();
  await expect(sheet.getByRole("heading", { name: person.title })).toBeVisible();

  // Back in the chat the note is still open beside the conversation.
  await page.getByRole("navigation", { name: "Views" }).getByRole("button", { name: "Chat" }).click();
  await expect(panel(page).getByRole("heading", { name: topic.title })).toBeVisible();
});

test("the notes a conversation was filed into open from the saved panel", async ({ page }) => {
  await open(page);
  const word = unique();
  await ask(page, `to be filed ${word}`);
  await page.getByRole("button", { name: "Save to brain", exact: true }).click();
  await expect(page.locator(".saved-state")).toHaveText(/^In the brain/, { timeout: 15_000 });
  if (!(await page.getByRole("dialog", { name: "Saved to the brain" }).count()))
    await page.locator(".saved-state").click();
  const saved = page.getByRole("dialog", { name: "Saved to the brain" });
  const name = (await saved.locator(".note-chip").first().textContent())!;
  await saved.getByRole("button", { name: `filed-${name}`, exact: true }).click();
  await expect(panel(page).getByRole("heading", { name: `Filed from ${name}` })).toBeVisible();
  // The note cites the conversation, which opens the same way.
  await panel(page).getByRole("button", { name, exact: true }).click();
  await expect(panel(page).locator(".note-panel-path")).toHaveText(new RegExp(`^conversations/.*${name}\\.md$`));
});

test("on a phone the note takes the screen", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 780 });
  await open(page);
  const { word, topic } = await twoNotes(page);
  await ask(page, `see [[pity-${word}]]`);
  await chip(page, `pity-${word}`).click();
  await expect(panel(page).getByRole("heading", { name: topic.title })).toBeVisible();
  const box = await panel(page).boundingBox();
  expect(box!.width).toBe(390);
  await panel(page).getByRole("button", { name: "Close note" }).click();
  await expect(panel(page)).toHaveCount(0);
});
