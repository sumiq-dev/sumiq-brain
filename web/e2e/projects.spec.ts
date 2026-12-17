import { expect, test, type Page } from "@playwright/test";
import {
  answers,
  ask,
  expectNoViolations,
  fileText,
  finished,
  open,
  sidebarThread,
  toolMessage,
  unique,
  vaultFile,
} from "./helpers";

// Projects: folders of code with their own conversations and a code map in the brain. The scripted model
// maps a project by listing its folder and writing a short note (see e2e/stack/server.py).

const dialog = (page: Page) => page.getByRole("dialog", { name: "Projects" });
const scopes = (page: Page) => page.getByRole("navigation", { name: "Project" });

async function openProjects(page: Page) {
  await page.getByRole("button", { name: "Manage projects" }).click();
  await expect(dialog(page)).toBeVisible();
  return dialog(page);
}

test("a project is added, mapped into the brain, worked in and removed", async ({ page }) => {
  await open(page);
  const word = unique();
  const name = `Shop ${word}`;
  const id = `shop-${word}`;

  const window = await openProjects(page);
  await expectNoViolations(page);
  // Code that is on the machine already is picked by walking to its folder. The app reaches its own projects
  // folder and the folders it was given.
  await window.getByRole("radio", { name: "An existing folder" }).check();
  const browser = window.getByRole("group", { name: "Pick a folder" });
  await expect(browser).toContainText("Folders the app can reach");
  await expect(browser.locator(".folder-list button")).toHaveCount(2);
  await expect(window.getByRole("button", { name: "Add project" })).toBeDisabled();
  await browser.getByRole("button", { name: /\/code$/ }).click();
  await browser.getByRole("button", { name: "games" }).click();
  await expect(browser.getByRole("button", { name: "kr-game git repository" })).toBeVisible();
  await browser.getByRole("button", { name: "kr-game git repository" }).click();
  await expect(browser).toContainText(/“Add project” adds .*\/code\/games\/kr-game \(a git repository\)\./);
  await expectNoViolations(page);
  await window.getByLabel("Name (default: the folder's)").fill(`Game ${word}`);
  await window.getByRole("button", { name: "Add project" }).click();
  const game = window.getByRole("listitem", { name: `Game ${word}` });
  await expect(game).toContainText("code/games/kr-game");
  await expect(game).toContainText("Pushes to git@github.com:someone/kr-game.git");
  // Its folder can't be made a project twice; then it is taken off the list again (the folder stays).
  await expect(browser.getByRole("button", { name: `kr-game project: Game ${word}` })).toBeVisible();
  page.once("dialog", (confirm) => confirm.accept());
  await game.getByRole("button", { name: `Remove Game ${word}` }).click();
  await expect(game).toHaveCount(0);
  await browser.getByRole("button", { name: "Up one folder" }).click();
  await browser.getByRole("button", { name: "Up one folder" }).click();
  await expect(browser).toContainText("Folders the app can reach");

  // A repository can be cloned, over https only.
  await window.getByRole("radio", { name: "Clone a repository" }).check();
  await window.getByLabel("Repository address (https)").fill("git@example.com:someone/project.git");
  await window.getByLabel("Name", { exact: true }).fill(`Bad ${word}`);
  await window.getByRole("button", { name: "Add project" }).click();
  await expect(window.getByRole("alert")).toHaveText("only https:// repository addresses can be cloned");

  // A new, empty project.
  await window.getByRole("radio", { name: "New, empty" }).check();
  await window.getByLabel("Name", { exact: true }).fill(name);
  await window.getByRole("button", { name: "Add project" }).click();
  const project = window.getByRole("listitem", { name });
  await expect(project).toContainText("No code map yet");
  await expect(project).toContainText(`workspaces/${id}`);
  expect(fileText(vaultFile(`projects/${id}/index.md`))).toContain(name);

  // Mapping it is a conversation of its own, which opens to be watched.
  await project.getByRole("button", { name: "Map", exact: true }).click();
  await expect(window).toHaveCount(0);
  await expect(sidebarThread(page, `Map of ${name}`)).toBeVisible();
  await finished(page);
  await expect(answers(page).last()).toContainText(`saved projects/${id}/${id}-code-map.md`);
  expect(fileText(vaultFile(`projects/${id}/${id}-code-map.md`))).toContain("## Where things are");

  // The map is in the brain, and opens beside the chat.
  await openProjects(page);
  await expect(project).toContainText(/^.*Mapped /);
  await expect(project.getByRole("button", { name: "Refresh map" })).toBeVisible();
  await project.getByRole("button", { name: "Code map" }).click();
  await expect(window).toHaveCount(0);
  await expect(page.getByRole("complementary", { name: "Note" })).toContainText(`${name} code map`);
  await page.getByRole("button", { name: "Close note" }).click();

  // A conversation in the project knows the project and its map, and can work on its files.
  await openProjects(page);
  await project.getByRole("button", { name: "New chat" }).click();
  await expect(scopes(page).getByRole("button", { name })).toHaveAttribute("aria-current", "true");
  await expect(page.getByRole("button", { name: `New chat in ${name}` })).toBeVisible();
  await expect(page.locator(".msg.user")).toHaveCount(0); // the empty new chat, not the mapping run
  await ask(page, "!context");
  const report = answers(page).last();
  await expect(report).toContainText(`project: ${name}`);
  await expect(report).toContainText("code-map: yes");
  await expect(report).toContainText("fs_write");
  await expect(report).toContainText("run_command");
  await expect(page.locator(".topbar .project-tag")).toHaveText("Project");
  await expect(page.locator(".topbar .recipe-name")).toHaveText(name);

  // The sidebar shows one project's chats at a time: this one's are the mapping run and the chat just had.
  const chats = page.getByRole("navigation", { name: "Conversations" });
  await expect(chats).toHaveAttribute("data-heading", `Chats in ${name}`);
  await expect(chats.locator(".thread")).toHaveCount(2);
  await expect(scopes(page).getByRole("button", { name })).toContainText("2");
  await scopes(page).getByRole("button", { name: "No project" }).click();
  await expect(chats).toHaveAttribute("data-heading", "Chats without a project");
  await expect(sidebarThread(page, `Map of ${name}`)).toHaveCount(0);
  await expect(page.locator(".topbar .project-tag")).toHaveCount(0);
  await expect(page.locator(".topbar .recipe-name")).toHaveText("Standard");
  await expect(page.getByRole("button", { name: "New chat", exact: true })).toBeVisible();
  // Opening a project's chat brings its project back; "New chat" then stays in it.
  await scopes(page).getByRole("button", { name }).click();
  await sidebarThread(page, `Map of ${name}`).locator(".thread-title").click();
  await page.getByRole("button", { name: `New chat in ${name}` }).click();
  await expect(page.locator(".msg.user")).toHaveCount(0);
  await expect(page.locator(".topbar .recipe-name")).toHaveText(name);
  await expectNoViolations(page);

  // Removing it leaves the folder and the notes where they are.
  await openProjects(page);
  page.once("dialog", (confirm) => {
    expect(confirm.message()).toContain("Its folder and its notes in the brain stay as they are.");
    confirm.accept();
  });
  await project.getByRole("button", { name: `Remove ${name}` }).click();
  await expect(project).toHaveCount(0);
  expect(fileText(vaultFile(`projects/${id}/${id}-code-map.md`))).toContain("## Where things are");
  await page.keyboard.press("Escape");
  await expect(window).toHaveCount(0);
  await expect(scopes(page).getByRole("button", { name })).toHaveCount(0);
  await expect(scopes(page).getByRole("button", { name: "No project" })).toHaveAttribute("aria-current", "true");
});

test("a folder on the user's own computer becomes a project through the connector", async ({ page, request }) => {
  await open(page);
  const word = unique();
  const name = `Laptop game ${word}`;
  const window = await openProjects(page);

  // The computers that run the connector are listed; connecting another one shows the command to run there.
  const computers = window.getByRole("region", { name: "Computers" });
  await expect(computers.getByRole("listitem", { name: "Test laptop" })).toContainText("Linux · connected");
  await computers.getByRole("button", { name: "Connect a computer" }).click();
  await expect(computers.locator(".machine-command")).toHaveText(
    /^brain connect http:\/\/127\.0\.0\.1:\d+ --code [A-Z2-9]{4}-[A-Z2-9]{4} --background$/,
  );
  await expect(computers).toContainText("The code works once, for 10 minutes.");
  await expect(computers).toContainText("stays connected without a terminal, also after a restart");
  await expectNoViolations(page);

  // A computer that connects with the code appears by itself; one that is gone can be removed.
  const code = /--code (\S+)/.exec((await computers.locator(".machine-command").textContent()) ?? "")?.[1];
  const paired = await request.post("/api/connector/pair", {
    data: { code, name: `Old desktop ${word}`, system: "Windows", version: 1 },
  });
  expect(paired.ok()).toBe(true);
  const old = computers.getByRole("listitem", { name: `Old desktop ${word}` });
  await expect(old).toContainText("Windows · not connected");
  await expect(computers.locator(".machine-command")).toHaveCount(0);
  page.once("dialog", (confirm) => confirm.accept());
  await old.getByRole("button", { name: `Remove Old desktop ${word}` }).click();
  await expect(old).toHaveCount(0);

  // Its folders are walked like the app's own, starting from what that computer shares.
  await window.getByRole("radio", { name: "An existing folder" }).check();
  const browser = window.getByRole("group", { name: "Pick a folder" });
  await browser.getByLabel("Where").selectOption({ label: "Test laptop" });
  await expect(browser).toContainText("This computer's places");
  await browser.getByRole("button", { name: /\/code$/ }).click();
  await browser.getByRole("button", { name: "games" }).click();
  await browser.getByRole("button", { name: /^kr-game/ }).click();
  await window.getByLabel("Name (default: the folder's)").fill(name);
  await window.getByRole("button", { name: "Add project" }).click();
  const project = window.getByRole("listitem", { name });
  await expect(project).toContainText("Test laptop: ");
  await expect(project).toContainText("Pushes to git@github.com:someone/kr-game.git");

  // A conversation in it reads and changes the files on that computer.
  await project.getByRole("button", { name: "New chat" }).click();
  await expect(page.locator(".msg.user")).toHaveCount(0);
  await ask(page, toolMessage("fs_read", { path: "README.md" }));
  await expect(answers(page).last()).toContainText("# KR game");
  await ask(page, "!context");
  await expect(answers(page).last()).toContainText(`project: ${name}`);

  await openProjects(page);
  page.once("dialog", (confirm) => confirm.accept());
  await project.getByRole("button", { name: `Remove ${name}` }).click();
  await expect(project).toHaveCount(0);
});
