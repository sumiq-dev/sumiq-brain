import { expect, test, type Page } from "@playwright/test";
import {
  callout,
  composer,
  expectNoViolations,
  mapNode,
  newChat,
  noteSheet,
  open,
  openBrain,
  TOKEN,
  unique,
  userMessages,
  writeNote,
} from "./helpers";

// The brain turns slowly on its own. With reduced motion it stands still, which is what a test that
// clicks on its points needs; the loading screen and the turning have their own test at the end.
test.use({ reducedMotion: "reduce" });

const FOLDERS = ["Projects", "Areas", "Topics", "People", "Journal", "Sources", "Conversations", "Inbox"];

/** Two notes of this test's own: a person, and a topic that links to the person. */
async function writeLinkedNotes(page: Page) {
  const word = unique();
  const person = { id: `people/mia-${word}.md`, title: `Mia ${word}` };
  const topic = { id: `topics/pity-${word}.md`, title: `Pity rules ${word}` };
  await writeNote(page, {
    path: person.id,
    title: person.title,
    summary: `Art lead of the game, test run ${word}.`,
    body: `Mia leads the art team (${word}).`,
  });
  await newChat(page);
  await writeNote(page, {
    path: topic.id,
    title: topic.title,
    summary: `Hard pity is ninety pulls, test run ${word}.`,
    body: `The hard pity is **90 pulls**. Decided by [[mia-${word}]].`,
  });
  return { word, person, topic };
}

const index = (page: Page) => page.locator(".hud-top");
const search = (page: Page) => page.getByLabel("Search notes");

test("the brain view maps the folders, and the address remembers it", async ({ page }) => {
  await open(page);
  await openBrain(page);
  await expect(page).toHaveURL(/[?&]view=brain/);
  await expect(composer(page)).toHaveCount(0);
  await expect(page.locator(".hud-bottom")).toContainText(/\d{2,} notes · \d{2,} folders · \d{2,} links/);
  await expect(page.locator(".hud-vault .hud-display")).toHaveText("e2e");
  await expect(page.locator(".hud-vault .hud-status")).toHaveText(
    /^(Brain online|No notes yet · drop files into the inbox)$/,
  );

  // Every top-level folder is on the map, named, and listed in the index with its number of notes.
  for (const folder of FOLDERS) {
    await expect(mapNode(page, `${folder.toLowerCase()}/index.md`).locator(".label")).toHaveText(folder);
    await expect(index(page).getByRole("button", { name: new RegExp(`^${folder}\\s*\\d{2,}$`) })).toBeVisible();
  }
  await expect(mapNode(page, "index.md")).toHaveClass(/root/);
  await expect(page.locator(".hud-scene canvas")).toHaveAttribute(
    "aria-label",
    /^Map of the brain: \d+ notes, \d+ links$/,
  );
  await expect(page.locator(".hud-scene")).toHaveAttribute("data-gl", "true");

  await page.reload();
  await expect(page.locator('.hud-scene[data-ready="true"]')).toBeVisible();

  await page.getByRole("navigation", { name: "Views" }).getByRole("button", { name: "Chat" }).click();
  await expect(composer(page)).toBeVisible();
  await expect(page).not.toHaveURL(/view=brain/);
});

test("notes an agent writes appear on the map, with the links between them", async ({ page }) => {
  await open(page);
  const { word, person, topic } = await writeLinkedNotes(page);
  await openBrain(page);

  await expect(mapNode(page, person.id)).toHaveClass(/note/);
  await expect(mapNode(page, topic.id)).toHaveClass(/note/);
  await expect(page.locator(".hud-scene")).not.toHaveAttribute("data-links", "0");

  // Searching lights the matches up on the map and lists them.
  await search(page).fill(word);
  await expect(page.locator(".hud-search .hud-hint")).toHaveText("02 matches");
  await expect(page.locator(".hud-results .hud-item")).toHaveText([topic.title, person.title]);
  await expect(mapNode(page, topic.id)).toHaveClass(/lit/);
  await expect(mapNode(page, "journal/index.md")).toHaveClass(/dim/);
  await expect(mapNode(page, topic.id).locator(".label")).toHaveText(topic.title);

  // Selecting the topic names it in large type, marks it on the map and shows its one link.
  await page.locator(".hud-results").getByRole("button", { name: topic.title }).click();
  await expect(callout(page).locator(".hud-display")).toHaveText(topic.title);
  await expect(callout(page)).toContainText(`Hard pity is ninety pulls, test run ${word}.`);
  await expect(callout(page).locator(".hud-tag")).toHaveText(["note", "topics", "01 links"]);
  await expect(mapNode(page, topic.id)).toHaveClass(/selected/);
  await expect(mapNode(page, person.id)).toHaveClass(/lit/);
  await expect(page.locator(".hud-scene")).toHaveAttribute("data-active-links", "1");
  await expect(page.locator(".hud-leader")).toHaveAttribute("d", /^M\d+,\d+ L/);
  await expect(index(page).getByRole("button", { name: /^Topics/ })).toHaveClass(/is-active/);

  // Opening it shows where it lives, what it links to, and the note itself.
  await callout(page).getByRole("button", { name: "→ Open note" }).click();
  const sheet = noteSheet(page);
  await expect(sheet.getByRole("heading", { name: topic.title })).toBeVisible();
  await expect(sheet.locator(".hud-facts dd").first()).toHaveText(topic.id);
  await expect(sheet.locator(".hud-facts")).toContainText("01 out · 00 in");
  await expect(sheet.locator(".hud-body strong")).toHaveText("90 pulls");
  await expect(sheet.locator(".hud-body .note-chip")).toHaveText(`mia-${word}`);
  await expect(callout(page)).toHaveCount(0);

  // Follow the link to the person, who is linked from the topic.
  await sheet.getByRole("button", { name: person.title }).click();
  await expect(sheet.getByRole("heading", { name: person.title })).toBeVisible();
  await expect(sheet.locator(".hud-facts")).toContainText("00 out · 01 in");
  await expect(sheet.locator(".hud-body")).toContainText(`Mia leads the art team (${word}).`);
  await expect(sheet.getByRole("button", { name: topic.title })).toBeVisible();
  await expect(mapNode(page, person.id)).toHaveClass(/selected/);

  await sheet.getByRole("button", { name: "← To map" }).click();
  await expect(noteSheet(page)).toHaveCount(0);
  await expect(callout(page).locator(".hud-display")).toHaveText(person.title);
});

test("a folder can be picked on the map or in the index, and lists its notes", async ({ page }) => {
  await open(page);
  const { person } = await writeLinkedNotes(page);
  await openBrain(page);

  // Pointing at a folder in the index lights up what is in it.
  await index(page)
    .getByRole("button", { name: /^People/ })
    .hover();
  await expect(mapNode(page, person.id)).toHaveClass(/lit/);
  await expect(mapNode(page, "journal/index.md")).toHaveClass(/dim/);

  // Clicked straight on the element: on a full map another point can lie in front of it.
  await mapNode(page, "people/index.md").dispatchEvent("click");
  await expect(callout(page).locator(".hud-display")).toHaveText("People");
  await expect(callout(page)).toContainText("One note per person");
  await expect(callout(page).locator(".hud-tag").first()).toHaveText("folder");
  await expect(callout(page).getByRole("button", { name: "→ Open note" })).toHaveCount(0);

  // Its notes are one click (or one Tab) away.
  const first = callout(page).locator(".hud-tagrow .hud-tag").first();
  const name = (await first.textContent())!;
  await first.click();
  await expect(callout(page).locator(".hud-display")).toHaveText(name);
  await expect(page.locator(".hud-node.selected")).toHaveAttribute("data-node", /^people\//);

  // A click on empty space lets go of the selection.
  await page.locator(".hud-scene").click({ position: { x: 500, y: 14 } });
  await expect(page.locator(".hud-node.selected")).toHaveCount(0);
  await expect(callout(page)).toHaveCount(0);
  await expect(page.locator(".hud-vault .hud-display")).toHaveText("e2e");
});

test("the map can be zoomed, dragged and fitted again", async ({ page }) => {
  await open(page);
  await openBrain(page);
  const level = (n: number) => page.getByRole("button", { name: `Zoom level ${n}` });
  const spot = async () => (await mapNode(page, "projects/index.md").locator(".mark").boundingBox())!;
  await expect(level(1)).toHaveAttribute("aria-pressed", "true");
  const start = await spot();

  await page.getByRole("button", { name: "Zoom in" }).click();
  await expect(level(2)).toHaveAttribute("aria-pressed", "true");
  await expect.poll(async () => JSON.stringify(await spot())).not.toBe(JSON.stringify(start)); // closer
  await level(4).click();
  await expect(level(4)).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "Zoom out" }).click();
  await expect(level(3)).toHaveAttribute("aria-pressed", "true");

  await page.getByRole("button", { name: "Fit" }).click();
  await expect(level(1)).toHaveAttribute("aria-pressed", "true");
  await expect.poll(spot).toEqual(start);

  // Dragging turns the brain and is not a click on a note.
  await page.mouse.move(700, 300);
  await page.mouse.down();
  await page.mouse.move(940, 380, { steps: 6 });
  await page.mouse.up();
  await expect
    .poll(async () => {
      const now = await spot();
      return Math.abs(now.x - start.x) + Math.abs(now.y - start.y);
    })
    .toBeGreaterThan(5);
  await expect(page.locator(".hud-node.selected")).toHaveCount(0);

  await page.mouse.wheel(0, -500);
  await expect(level(1)).toHaveAttribute("aria-pressed", "false");
  await page.getByRole("button", { name: "Fit" }).click();
  await expect(level(1)).toHaveAttribute("aria-pressed", "true");
  await expect.poll(spot).toEqual(start);

  // The readouts follow the pointer.
  await page.mouse.move(720, 450);
  await expect(page.locator(".hud-coords")).toHaveText(/^X 0\.\d{3} · Y 0\.\d{3}$/);
});

test("a search without a match says so", async ({ page }) => {
  await open(page);
  await openBrain(page);
  await search(page).fill("zzz-no-such-note");
  await expect(page.locator(".hud-search .hud-hint")).toHaveText("00 matches");
  await expect(page.locator(".hud-results .hud-item")).toHaveCount(0);
  await expect(mapNode(page, "projects/index.md")).toHaveClass(/dim/);
  await search(page).fill("");
  await expect(mapNode(page, "projects/index.md")).not.toHaveClass(/dim/);
});

test("Sync picks up notes written while the map is open", async ({ page, request }) => {
  await open(page);
  await openBrain(page);
  const word = unique();
  const id = `journal/entry-${word}.md`;
  await expect(mapNode(page, id)).toHaveCount(0);

  // Another conversation (here: straight through the API) writes a note in the meantime.
  const headers = { Authorization: `Bearer ${TOKEN}` };
  const thread = await (await request.post("/api/threads", { headers, data: { recipe: "standard" } })).json();
  const args = { path: id, title: `Entry ${word}`, summary: `Journal entry of test run ${word}.`, body: "Met Mia." };
  await request.post(`/api/threads/${thread.id}/messages`, {
    headers,
    data: { text: `!tool write_note ${JSON.stringify(args)}` },
  });
  await expect.poll(async () => (await request.get(`/api/notes/${id}`, { headers })).status()).toBe(200);

  await page.getByRole("button", { name: "↻ Sync" }).click();
  await expect(mapNode(page, id)).toHaveCount(1);
  await search(page).fill(word);
  await expect(page.locator(".hud-results").getByRole("button", { name: `Entry ${word}` })).toBeVisible();
});

test("the brain view leads back to the open conversation", async ({ page }) => {
  await open(page);
  const { topic } = await writeLinkedNotes(page);
  await openBrain(page);
  await expect(mapNode(page, topic.id)).toHaveCount(1);

  await page.getByRole("button", { name: "Ask the brain →" }).click();
  await expect(composer(page)).toBeVisible();
  await expect(userMessages(page)).toHaveCount(1);

  await openBrain(page);
  await page.getByRole("navigation", { name: "Views" }).getByRole("button", { name: "Chat" }).click();
  await expect(userMessages(page)).toHaveCount(1);
});

test("the map can be used with the keyboard alone", async ({ page }) => {
  await open(page);
  const { word, topic } = await writeLinkedNotes(page);
  await openBrain(page);

  await search(page).focus();
  await page.keyboard.type(word);
  await page.keyboard.press("Tab");
  await expect(page.locator(".hud-results .hud-item").first()).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(callout(page).locator(".hud-display")).toHaveText(topic.title);

  await callout(page).getByRole("button", { name: "→ Open note" }).focus();
  await page.keyboard.press("Enter");
  await expect(noteSheet(page).getByRole("heading", { name: topic.title })).toBeVisible();
  await noteSheet(page).getByRole("button", { name: "← To map" }).focus();
  await page.keyboard.press("Enter");
  await expect(noteSheet(page)).toHaveCount(0);
});

test("notes can only be read through the API with the token, and only notes", async ({ request }) => {
  const headers = { Authorization: `Bearer ${TOKEN}` };
  expect((await request.get("/api/notes/projects/index.md")).status()).toBe(401);
  expect((await request.get("/api/notes/projects/index.md", { headers })).status()).toBe(200);
  for (const path of ["brain.yaml", "..%2F..%2Fconfig%2Fconfig.yaml", ".git/config", "projects/none.md"]) {
    expect((await request.get(`/api/notes/${path}`, { headers })).status(), path).toBe(404);
  }
});

for (const colorScheme of ["light", "dark"] as const) {
  test(`the brain view has no accessibility violations in ${colorScheme} mode`, async ({ browser }) => {
    const context = await browser.newContext({ colorScheme });
    const page = await context.newPage();
    await open(page);
    const { word, topic } = await writeLinkedNotes(page);
    await openBrain(page);
    await expectNoViolations(page);

    await search(page).fill(word);
    await page.locator(".hud-results").getByRole("button", { name: topic.title }).click();
    await expect(callout(page).locator(".hud-display")).toHaveText(topic.title);
    await expectNoViolations(page);

    await callout(page).getByRole("button", { name: "→ Open note" }).click();
    await expect(noteSheet(page).locator(".hud-body .markdown")).toBeVisible();
    await page.waitForTimeout(1600); // the note rises into place; contrast is measured once it is still
    await expectNoViolations(page);
    await context.close();
  });
}

test.describe("with motion", () => {
  test.use({ reducedMotion: "no-preference" });

  test("the first visit shows a loading screen that opens onto the turning brain", async ({ page }) => {
    await open(page);
    await page.evaluate(() => sessionStorage.removeItem("ai-brain-entered"));
    await page.getByRole("navigation", { name: "Views" }).getByRole("button", { name: "Brain" }).click();

    const loader = page.getByRole("status");
    await expect(loader).toHaveAttribute("aria-label", /^Reading the brain: \d+ percent$/);
    await expect(page.locator(".loader-counter")).toHaveText(/^\d{2,3}$/);
    await expect(page.locator(".loader")).toHaveClass(/open/, { timeout: 8000 });
    await expect(page.locator(".loader")).toHaveCount(0);
    await expect(page.locator('.hud-scene[data-ready="true"]')).toBeVisible();

    // Left alone, the brain turns: a folder is somewhere else a moment later.
    const mark = mapNode(page, "projects/index.md").locator(".mark");
    const before = (await mark.boundingBox())!;
    await expect.poll(async () => (await mark.boundingBox())!.x, { timeout: 8000 }).not.toBe(before.x);

    // The second visit in the same session goes straight in.
    await page.getByRole("button", { name: "Ask the brain →" }).click();
    await page.getByRole("navigation", { name: "Views" }).getByRole("button", { name: "Brain" }).click();
    await expect(page.locator('.hud-scene[data-ready="true"]')).toBeVisible();
    await expect(page.locator(".loader")).toHaveCount(0);
  });
});
