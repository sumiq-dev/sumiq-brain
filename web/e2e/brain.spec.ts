import { expect, test, type Page } from "@playwright/test";
import {
  brainPanel,
  composer,
  expectNoViolations,
  mapNode,
  newChat,
  open,
  openBrain,
  TOKEN,
  unique,
  userMessages,
  writeNote,
} from "./helpers";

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

test("the brain view maps the folders, and the address remembers it", async ({ page }) => {
  await open(page);
  await openBrain(page);
  await expect(page.locator(".topbar .title")).toHaveText("Brain");
  await expect(page).toHaveURL(/[?&]view=brain/);
  await expect(composer(page)).toHaveCount(0);
  await expect(brainPanel(page).locator(".brain-stats")).toHaveText(
    /^[\d,]+ notes? · [\d,]+ folders? · [\d,]+ links?$/,
  );

  // Every top-level folder is on the map, named, and listed next to it.
  for (const folder of FOLDERS) {
    await expect(mapNode(page, `${folder.toLowerCase()}/index.md`).locator("text")).toHaveText(folder);
    await expect(brainPanel(page).getByRole("heading", { name: folder, exact: true })).toBeVisible();
  }
  await expect(mapNode(page, "index.md")).toHaveClass(/root/);
  await expect(page.locator(".brain-canvas svg")).toHaveAttribute("aria-label", /^Map of the brain: [\d,]+ notes? in/);

  await page.reload();
  await expect(page.locator(".brain-canvas svg")).toBeVisible();
  await expect(page.locator(".topbar .title")).toHaveText("Brain");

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
  // One line from each note to its folder, and one between the two notes.
  await expect(page.locator(".brain-edge.link")).not.toHaveCount(0);

  await page.getByLabel("Search notes").fill(word);
  await expect(brainPanel(page).locator(".brain-item")).toHaveText([topic.title, person.title]);
  await expect(mapNode(page, topic.id)).not.toHaveClass(/dim/);
  await expect(mapNode(page, "journal/index.md")).toHaveClass(/dim/);
  await expect(mapNode(page, topic.id).locator("text")).toHaveText(topic.title);

  // The topic: its summary, where it lives, what it links to, and the note itself.
  await brainPanel(page).getByRole("button", { name: topic.title }).click();
  const panel = brainPanel(page);
  await expect(panel.getByRole("heading", { name: topic.title })).toBeVisible();
  await expect(panel.locator(".brain-path")).toHaveText(topic.id);
  await expect(panel).toContainText(`Hard pity is ninety pulls, test run ${word}.`);
  await expect(panel.locator(".brain-body strong")).toHaveText("90 pulls");
  await expect(panel.locator(".brain-body .note-chip")).toHaveText(`mia-${word}`);
  await expect(panel.locator(".brain-links").filter({ hasText: "Links to" }).getByRole("button")).toHaveText([
    person.title,
  ]);
  await expect(mapNode(page, topic.id)).toHaveClass(/selected/);
  await expect(mapNode(page, person.id)).not.toHaveClass(/dim/);
  await expect(page.locator(".brain-edge.link.active")).toHaveCount(1);

  // Follow the link to the person, who is linked from the topic.
  await panel.getByRole("button", { name: person.title }).click();
  await expect(panel.getByRole("heading", { name: person.title })).toBeVisible();
  await expect(panel.locator(".brain-meta")).toContainText("note");
  await expect(panel.locator(".brain-body")).toContainText(`Mia leads the art team (${word}).`);
  await expect(panel.locator(".brain-links").filter({ hasText: "Linked from" }).getByRole("button")).toHaveText([
    topic.title,
  ]);
  await expect(mapNode(page, person.id)).toHaveClass(/selected/);

  await panel.getByRole("button", { name: "All notes" }).click();
  await expect(panel.locator(".brain-item")).toHaveText([topic.title, person.title]);
  await expect(page.locator(".brain-node.selected")).toHaveCount(0);
});

test("a folder on the map can be clicked, and hovering says what it is", async ({ page }) => {
  await open(page);
  const { person } = await writeLinkedNotes(page);
  await openBrain(page);

  await mapNode(page, "people/index.md").locator(".mark").hover();
  const tip = page.locator(".brain-tip");
  await expect(tip).toContainText("People");
  await expect(tip).toContainText("One note per person");

  await mapNode(page, "people/index.md").locator(".mark").click();
  const panel = brainPanel(page);
  await expect(panel.getByRole("heading", { name: "People" })).toBeVisible();
  await expect(panel.locator(".brain-meta")).toContainText("folder");
  await expect(
    panel.locator(".brain-links").filter({ hasText: "Contains" }).getByRole("button", { name: person.title }),
  ).toBeVisible();
  await expect(panel.locator(".brain-body")).toHaveCount(0);
  await expect(tip).toHaveCount(0);

  // A click on empty space lets go of the selection.
  await page.locator(".brain-canvas").click({ position: { x: 6, y: 6 } });
  await expect(page.locator(".brain-node.selected")).toHaveCount(0);
  await expect(panel.getByRole("button", { name: "All notes" })).toHaveCount(0);
});

test("the map can be zoomed, dragged and fitted again", async ({ page }) => {
  await open(page);
  await openBrain(page);
  const world = page.locator(".brain-canvas svg > g");
  await expect(world).toHaveAttribute("transform", "translate(0 0) scale(1)");

  await page.getByRole("button", { name: "Zoom in" }).click();
  await expect(world).toHaveAttribute("transform", "translate(0 0) scale(1.4)");
  await page.getByRole("button", { name: "Zoom out" }).click();
  await page.getByRole("button", { name: "Zoom out" }).click();
  await expect(world).toHaveAttribute("transform", /scale\(0\.71/);

  const box = (await page.locator(".brain-canvas").boundingBox())!;
  await page.mouse.move(box.x + 30, box.y + 30);
  await page.mouse.down();
  await page.mouse.move(box.x + 130, box.y + 90, { steps: 5 });
  await page.mouse.up();
  await expect(world).not.toHaveAttribute("transform", /^translate\(0 0\)/);
  // Dragging the map is not a click on a note.
  await expect(page.locator(".brain-node.selected")).toHaveCount(0);

  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.wheel(0, -400);
  await expect(world).toHaveAttribute("transform", /scale\(1\.[0-9]/);

  await page.getByRole("button", { name: "Fit" }).click();
  await expect(world).toHaveAttribute("transform", "translate(0 0) scale(1)");
});

test("a search without a match says so", async ({ page }) => {
  await open(page);
  await openBrain(page);
  await page.getByLabel("Search notes").fill("zzz-no-such-note");
  await expect(brainPanel(page)).toContainText("Nothing matches “zzz-no-such-note”.");
  await expect(mapNode(page, "projects/index.md")).toHaveClass(/dim/);
  await page.getByLabel("Search notes").fill("");
  await expect(mapNode(page, "projects/index.md")).not.toHaveClass(/dim/);
});

test("Refresh picks up notes written while the map is open", async ({ page, request }) => {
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
  await expect.poll(async () => await (await request.get(`/api/notes/${id}`, { headers })).status()).toBe(200);

  await page.getByRole("button", { name: "Refresh" }).click();
  await expect(mapNode(page, id)).toHaveCount(1);
  await page.getByLabel("Search notes").fill(word);
  await expect(brainPanel(page).getByRole("button", { name: `Entry ${word}` })).toBeVisible();
});

test("opening a conversation or a new chat leaves the brain view", async ({ page }) => {
  await open(page);
  const { topic } = await writeLinkedNotes(page);
  await openBrain(page);
  await page.locator(".thread-title").first().click();
  await expect(composer(page)).toBeVisible();
  await expect(userMessages(page)).toHaveCount(1);

  await openBrain(page);
  await expect(mapNode(page, topic.id)).toHaveCount(1);
  await page.getByRole("button", { name: "New chat", exact: true }).click();
  await expect(composer(page)).toBeVisible();
  await expect(page.getByRole("heading", { name: "Standard" })).toBeVisible();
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
    const { topic } = await writeLinkedNotes(page);
    await openBrain(page);
    await expectNoViolations(page);
    await brainPanel(page).getByRole("button", { name: topic.title }).click();
    await expect(brainPanel(page).locator(".brain-body .markdown")).toBeVisible();
    await expectNoViolations(page);
    await context.close();
  });
}
