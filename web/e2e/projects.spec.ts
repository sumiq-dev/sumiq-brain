import { expect, test, type Page } from "@playwright/test";
import {
  answers,
  ask,
  expectNoViolations,
  fileText,
  finished,
  open,
  sidebarThread,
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
  // Code that is in the projects folder already can be picked; a repository can be cloned.
  await window.getByRole("radio", { name: "A folder that is there" }).check();
  await expect(window.getByLabel(/^Folder in /).locator("option")).toHaveText(["sample-shop"]);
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
