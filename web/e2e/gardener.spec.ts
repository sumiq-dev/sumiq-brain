import { expect, test, type Page } from "@playwright/test";
import {
  ask,
  expectNoViolations,
  fileText,
  newChat,
  noteSheet,
  open,
  openBrain,
  toolMessage,
  unique,
  vaultFile,
  writeNote,
} from "./helpers";

// The gardener's window, in the Brain view: start a run, see what it fixed and what it suggests, take the run back. The
// scripted model plays the gardener (see e2e/stack/server.py): it takes the brackets off links that lead
// nowhere. The brain is shared with the other tests, so this one only looks at its own notes.

const dialog = (page: Page) => page.getByRole("dialog", { name: "Gardener" });

async function openGardener(page: Page) {
  await page.getByRole("button", { name: "❋ Gardener" }).click();
  await expect(dialog(page)).toBeVisible();
  return dialog(page);
}

test("a run repairs what it can, suggests the rest, and can be taken back", async ({ page }) => {
  await open(page);
  const word = unique();
  const lost = {
    path: `areas/lost-${word}.md`,
    title: `Lost ${word}`,
    summary: "A note with a link that leads nowhere.",
    body: `See [[gone-${word}]] for the rest.`,
  };
  await writeNote(page, lost);
  await newChat(page);
  await writeNote(page, { path: `topics/twin-${word}.md`, title: `Twin ${word}`, summary: "One.", body: "First." });
  await newChat(page);
  await writeNote(page, { path: `areas/twin-b-${word}.md`, title: `Twin ${word}`, summary: "Two.", body: "Second." });

  // The gardener tends the brain, so it lives in the Brain view, not in the chat.
  await expect(page.getByRole("button", { name: "Gardener", exact: false })).toHaveCount(0);
  await openBrain(page);
  const window = await openGardener(page);
  await expect(window).toContainText("It only runs when you start it.");
  await window.getByRole("button", { name: "Run now" }).click();
  await expect(window.getByRole("button", { name: "Working…" })).toBeDisabled();
  await expect(window.getByRole("button", { name: "Run now" })).toBeEnabled({ timeout: 20_000 });

  const last = window.getByRole("region", { name: "Last run" });
  await expect(last.locator(".gardener-outcome")).toHaveText(/^Fixed \d+/);
  await expect(last).toContainText(/Took the brackets off \d+ link\(s\) that led nowhere\./);
  const row = last.locator(".filing-row").filter({ hasText: lost.title });
  await expect(row.locator(".filing-kind")).toHaveText("Updated");
  await row.getByRole("button", { name: `what changed in ${lost.title}` }).click();
  await expect(row.locator(".filing-diff")).toContainText(`-See [[gone-${word}]] for the rest.`);
  await expect(row.locator(".filing-diff")).toContainText(`+See gone-${word} for the rest.`);
  expect(fileText(vaultFile(lost.path))).toContain(`See gone-${word} for the rest.`);

  // Two notes with one title: named, not merged.
  const twins = last.locator(".gardener-list li").filter({ hasText: `twin-${word}` });
  await expect(twins.getByRole("button")).toHaveText([`areas/twin-b-${word}`, `topics/twin-${word}`]);
  await expectNoViolations(page);

  // A note in the window opens on the map.
  await twins.getByRole("button", { name: `topics/twin-${word}` }).click();
  await expect(window).toHaveCount(0);
  await expect(noteSheet(page).getByRole("heading", { name: `Twin ${word}` })).toBeVisible();
  await noteSheet(page).getByRole("button", { name: "← To map" }).click();

  // Taking the run back puts the link where it was. It is not "repaired" the same way again.
  await openGardener(page);
  page.once("dialog", (confirm) => {
    expect(confirm.message()).toContain("Take this run back?");
    confirm.accept();
  });
  await window.getByRole("button", { name: "Undo this run" }).click();
  await expect(last.locator(".gardener-outcome")).toHaveText("Taken back: the notes are as they were before this run.");
  expect(fileText(vaultFile(lost.path))).toContain(`See [[gone-${word}]] for the rest.`);
  await window.getByRole("button", { name: "Run now" }).click();
  await expect(window.getByRole("region", { name: "Earlier runs" })).toContainText("Taken back", { timeout: 20_000 });
  await expect(last.locator(".gardener-list li").filter({ hasText: `lost-${word}` })).toContainText(
    "you took the fix back",
  );
  expect(fileText(vaultFile(lost.path))).toContain(`[[gone-${word}]]`);

  await page.keyboard.press("Escape");
  await expect(window).toHaveCount(0);
});

test("a note an agent reached only through search is listed, opens on the map and can be taken off", async ({
  page,
}) => {
  await open(page);
  const word = unique();
  const hidden = {
    path: `areas/hidden-${word}.md`,
    title: `Hidden ${word}`,
    summary: "A note that the folders read below do not list.",
    body: `The word to look for is zebra${word}.`,
  };
  await writeNote(page, hidden);
  await newChat(page);
  // The agent looks through one folder, gives up, searches, and opens what the search turned up.
  await ask(
    page,
    [
      toolMessage("read_index", { path: "projects" }),
      toolMessage("search", { query: `zebra${word}` }),
      toolMessage("read_note", { name: `hidden-${word}` }),
    ].join("\n"),
  );

  await openBrain(page);
  const window = await openGardener(page);
  const misses = window.getByRole("region", { name: "Found only by search" });
  const row = misses.locator("li").filter({ hasText: hidden.title });
  await expect(row).toContainText(`Searched for “zebra${word}” · once · after looking in projects`);
  await expectNoViolations(page);

  await row.getByRole("button", { name: hidden.title, exact: true }).click();
  await expect(window).toHaveCount(0);
  await expect(noteSheet(page).getByRole("heading", { name: hidden.title })).toBeVisible();
  await noteSheet(page).getByRole("button", { name: "← To map" }).click();

  await openGardener(page);
  await row.getByRole("button", { name: `Seen, take ${hidden.title} off the list` }).click();
  await expect(row).toHaveCount(0);
});
