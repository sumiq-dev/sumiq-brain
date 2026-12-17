import { expect, test, type Page } from "@playwright/test";
import {
  answers,
  ask,
  expectNoViolations,
  fileText,
  newChat,
  open,
  openSaved,
  savedPanel,
  savedState,
  sidebarThread,
  toolMessage,
  unique,
  vaultFiles,
  writeNote,
} from "./helpers";

// Saving a conversation into the brain: the transcript at once, then the librarian (the scripted model
// plays it, see e2e/stack/server.py) files it into notes.

const saveButton = (page: Page) => page.getByRole("button", { name: "Save to brain", exact: true });

/** The saved conversation's name in the brain, read from the panel. */
async function savedName(page: Page): Promise<string> {
  const name = (await (await openSaved(page)).locator(".note-chip").first().textContent()) || "";
  await page.keyboard.press("Escape");
  await expect(savedPanel(page)).toHaveCount(0);
  return name;
}

const transcriptOf = (name: string) => {
  const file = vaultFiles("conversations").find((f) => f.endsWith(`${name}/transcript.md`));
  if (!file) throw new Error(`no transcript for ${name}`);
  return fileText(file);
};

test("a conversation is saved, filed into notes, and shown as in the brain", async ({ page }) => {
  await open(page);
  await expect(saveButton(page)).toHaveCount(0); // nothing to save in an empty chat
  const word = unique();
  await ask(page, `pity rules ${word}`);
  await ask(page, toolMessage("web_search", { query: `gacha ${word}`, limit: 1 }));

  await saveButton(page).click();
  await expect(savedState(page)).toHaveText("Filing into the brain…");
  await expect(saveButton(page)).toHaveCount(0);
  await expect(savedState(page)).toHaveText("In the brain · 1 note", { timeout: 15_000 });
  await expect(sidebarThread(page, `pity rules ${word}`)).toContainText("in the brain");

  // The librarian is done: the panel opens by itself and says what it did.
  const panel = savedPanel(page);
  await expect(panel).toBeVisible();
  await expect(panel).toContainText("A test conversation.");
  const name = (await panel.locator(".note-chip").first().textContent())!;
  expect(name).toMatch(new RegExp(`^\\d{4}-\\d{2}-\\d{2}-pity-rules-${word}$`));
  await expect(panel).toContainText("Filed into");
  await expect(panel.getByRole("button", { name: `filed-${name}`, exact: true })).toBeVisible();
  await expectNoViolations(page);
  await page.keyboard.press("Escape");
  await expect(panel).toHaveCount(0);

  // In the brain: the cleaned transcript, and the note the librarian wrote from it.
  const transcript = transcriptOf(name);
  expect(transcript).toContain(`# pity rules ${word}`);
  expect(transcript).toContain(`## User\n\npity rules ${word}`);
  expect(transcript).toContain(`## Assistant\n\nEcho from scripted-1: pity rules ${word}`);
  // A web search keeps its query and where the results were, not the tool's whole output.
  expect(transcript).toContain(
    `- used \`web_search\`: gacha ${word}\n  - Result 1 for gacha ${word} <https://example.com/1>`,
  );
  expect(transcript.split("Snippet 1")).toHaveLength(2); // once, where the assistant quoted it
  const note = vaultFiles("topics").find((f) => f.endsWith(`filed-${name}.md`));
  expect(fileText(note!)).toContain(`Kept from [[${name}]].`);

  // Still there after a reload.
  await page.reload();
  await expect(savedState(page)).toHaveText("In the brain · 1 note");
});

test("messages after saving can be saved too, into the same conversation", async ({ page }) => {
  await open(page);
  const word = unique();
  await ask(page, `first part ${word}`);
  await saveButton(page).click();
  await expect(savedState(page)).toHaveText("In the brain · 1 note", { timeout: 15_000 });
  const more = page.getByRole("button", { name: "Save new messages" });
  await expect(more).toHaveCount(0);
  const name = await savedName(page);

  await ask(page, `second part ${word}`);
  await expect(more).toBeVisible();
  await openSaved(page);
  await expect(savedPanel(page)).toContainText("Messages since then are not in the brain yet.");
  await page.keyboard.press("Escape");
  expect(transcriptOf(name)).not.toContain(`second part ${word}`);

  await more.click();
  await expect(savedState(page)).toHaveText("Filing into the brain…");
  await expect(savedState(page)).toHaveText("In the brain · 1 note", { timeout: 15_000 });
  await expect(more).toHaveCount(0);
  expect(await savedName(page)).toBe(name);
  expect(transcriptOf(name)).toContain(`## User\n\nsecond part ${word}`);
  await openSaved(page);
  await expect(savedPanel(page)).toContainText("A test conversation, continued.");
  expect(vaultFiles("conversations").filter((f) => f.includes(word) && f.endsWith("transcript.md"))).toHaveLength(1);
});

test("when the librarian can't file it, the transcript is safe and filing can be tried again", async ({ page }) => {
  await open(page);
  const word = unique();
  await ask(page, `hard case ${word} !unfiled`);
  await saveButton(page).click();
  await expect(savedState(page)).toHaveText("Saved, not filed yet", { timeout: 15_000 });
  await expect(page.getByRole("button", { name: "File now" })).toBeVisible();
  await savedState(page).click();
  await expect(savedPanel(page)).toContainText("it couldn't be filed into notes yet");
  const name = (await savedPanel(page).locator(".note-chip").first().textContent())!;
  expect(transcriptOf(name)).toContain(`hard case ${word}`);
  await page.keyboard.press("Escape");

  await page.getByRole("button", { name: "File now" }).click();
  await expect(savedState(page)).toHaveText("Filing into the brain…");
  await expect(savedState(page)).toHaveText("Saved, not filed yet", { timeout: 15_000 });
});

test("secrets in a conversation don't reach the brain", async ({ page }) => {
  await open(page);
  const word = unique();
  const key = ["sk", "test", "a1b2c3d4e5f6g7h8i9j0", word].join("-"); // looks like an API key, is none
  await ask(page, `my key ${word} is ${key} and PASSWORD=hunter2-${word}`);
  await saveButton(page).click();
  await expect(savedState(page)).toHaveText("In the brain · 1 note", { timeout: 15_000 });
  const transcript = transcriptOf(await savedName(page));
  expect(transcript).toContain(`my key ${word} is [redacted] and PASSWORD=[redacted]`);
  expect(transcript).not.toContain(key);
  expect(transcript).not.toContain("hunter2");
});

test("saving belongs to its conversation and waits for the answer", async ({ page }) => {
  await open(page);
  const word = unique();
  await ask(page, `saved one ${word}`);
  await saveButton(page).click();
  await expect(savedState(page)).toHaveText("In the brain · 1 note", { timeout: 15_000 });

  await newChat(page);
  await expect(savedState(page)).toHaveCount(0);
  await expect(saveButton(page)).toHaveCount(0);
  await ask(page, `other one ${word}`);
  await expect(saveButton(page)).toBeEnabled();
  await expect(sidebarThread(page, `other one ${word}`)).not.toContainText("in the brain");

  // While an answer is being written there is nothing complete to save.
  await page.getByPlaceholder(/^Message/).fill("!slow");
  await page.getByPlaceholder(/^Message/).press("Enter");
  await expect(page.getByText("Working…")).toBeVisible();
  await expect(saveButton(page)).toBeDisabled();
  await page.getByRole("button", { name: "Stop", exact: true }).click();
  await expect(saveButton(page)).toBeEnabled();
  await expect(answers(page).first()).toBeVisible();

  await sidebarThread(page, `saved one ${word}`).getByRole("button").first().click();
  await expect(savedState(page)).toHaveText("In the brain · 1 note");
});

test("the agent saves the conversation when asked to in the chat", async ({ page }) => {
  await open(page);
  const word = unique();
  await ask(page, `asked in chat ${word}\n${toolMessage("save_conversation", {})}`);
  await expect(answers(page).last()).toContainText("Tool said: This conversation will be saved into the brain");
  // Saved when the answer was complete, without the button; the top bar follows the filing as usual.
  await expect(saveButton(page)).toHaveCount(0);
  await expect(savedState(page)).toHaveText("In the brain · 1 note", { timeout: 15_000 });
  await expect(page.getByRole("button", { name: "Save new messages" })).toHaveCount(0);
  const transcript = transcriptOf(await savedName(page));
  expect(transcript).toContain(`asked in chat ${word}`);
  expect(transcript).toContain("## Assistant\n\nTool said: This conversation will be saved"); // the answer is in it
});

test("what the librarian changed can be looked over and taken back", async ({ page }) => {
  await open(page);
  const word = unique();
  const old = {
    path: `topics/banners-${word}.md`,
    title: `Banners ${word}`,
    summary: "Banner rules.",
    body: "Monthly.",
  };
  await writeNote(page, old);
  await newChat(page);
  await ask(page, `banner talk ${word} !append banners-${word}`);
  await saveButton(page).click();
  await expect(savedState(page)).toHaveText("In the brain · 2 notes", { timeout: 15_000 });

  const panel = savedPanel(page);
  await expect(panel).toBeVisible(); // by itself, once the librarian is done
  const name = (await panel.locator(".note-chip").first().textContent())!;
  await expect(panel).toContainText("What the librarian changed");
  const rows = panel.locator(".filing-row");
  await expect(rows).toHaveCount(2);
  const made = rows.filter({ hasText: `Filed from ${name}` });
  const changed = rows.filter({ hasText: old.title });
  await expect(made.locator(".filing-kind")).toHaveText("New");
  await expect(changed.locator(".filing-kind")).toHaveText("Updated");
  await changed.getByRole("button", { name: `what changed in ${old.title}` }).click();
  await expect(changed.locator(".filing-diff")).toContainText(`+Noted in [[${name}]].`);
  await expectNoViolations(page);

  // A note in the list opens beside the conversation, like everywhere else.
  await changed.getByRole("button", { name: old.title, exact: true }).click();
  await expect(
    page.getByRole("complementary", { name: "Note" }).getByRole("heading", { name: old.title }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Close note" }).click();

  // Taking it back: the notes are as before, the transcript stays, and nothing files it again by itself.
  await openSaved(page);
  page.once("dialog", (dialog) => {
    expect(dialog.message()).toContain("Put these 2 notes back as they were");
    dialog.accept();
  });
  await panel.getByRole("button", { name: "Undo filing" }).click();
  await expect(savedState(page)).toHaveText("Saved, filing undone");
  await expect(panel).toContainText("You took the filing back");
  await expect(panel).not.toContainText("What the librarian changed");
  expect(vaultFiles("topics").filter((f) => f.endsWith(`filed-${name}.md`))).toHaveLength(0);
  expect(fileText(vaultFiles("topics").find((f) => f.endsWith(`banners-${word}.md`))!)).not.toContain("Noted in");
  expect(transcriptOf(name)).toContain(`banner talk ${word}`);
  await page.keyboard.press("Escape");

  await page.getByRole("button", { name: "File now" }).click();
  await expect(savedState(page)).toHaveText("In the brain · 2 notes", { timeout: 15_000 });
  await expect(panel.locator(".filing-row")).toHaveCount(2);
});

test("undo can be called off", async ({ page }) => {
  await open(page);
  const word = unique();
  await ask(page, `keep it ${word}`);
  await saveButton(page).click();
  await expect(savedState(page)).toHaveText("In the brain · 1 note", { timeout: 15_000 });
  const panel = await openSaved(page);
  page.once("dialog", (dialog) => {
    expect(dialog.message()).toContain("Put this note back as it was");
    dialog.dismiss();
  });
  await panel.getByRole("button", { name: "Undo filing" }).click();
  await expect(savedState(page)).toHaveText("In the brain · 1 note");
  await expect(panel.locator(".filing-row")).toHaveCount(1);
});
