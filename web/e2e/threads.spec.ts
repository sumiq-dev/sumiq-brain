import { expect, test } from "@playwright/test";
import {
  answers,
  ask,
  chooseRecipe,
  deleteButton,
  finished,
  newChat,
  open,
  send,
  sidebarThread,
  stopButton,
  unique,
  userMessages,
} from "./helpers";

test("conversations are listed, newest first, and can be switched between", async ({ page }) => {
  await open(page);
  const first = `first topic ${unique()}`;
  const second = `second topic ${unique()}`;
  await ask(page, first);
  const firstUrl = page.url();

  await newChat(page);
  await ask(page, second);
  expect(page.url()).not.toBe(firstUrl);
  await expect(sidebarThread(page, second)).toHaveClass(/active/);
  await expect(sidebarThread(page, first)).not.toHaveClass(/active/);

  await sidebarThread(page, first).locator(".thread-title").click();
  await expect(userMessages(page)).toHaveText([first]);
  await expect(answers(page)).toHaveText([`Echo from scripted-1: ${first}`]);
  await expect(page).toHaveURL(firstUrl);
  await expect(page.locator(".topbar .title")).toHaveText(first);
  await expect(sidebarThread(page, first)).toHaveClass(/active/);

  await sidebarThread(page, second).locator(".thread-title").click();
  await expect(userMessages(page)).toHaveText([second]);
});

test("a long first message becomes a short title", async ({ page }) => {
  await open(page);
  const text = `${unique()} ${"a very long question ".repeat(8)}`.trim();
  await ask(page, text);
  await expect(page.locator(".topbar .title")).toHaveText(text.slice(0, 60).trim());
});

test("New chat leaves the conversation and clears its link", async ({ page }) => {
  await open(page);
  const text = `to be left ${unique()}`;
  await ask(page, text);
  await expect(page).toHaveURL(/\?t=/);

  await newChat(page);
  await expect(page.getByRole("heading", { name: "Standard" })).toBeVisible();
  await expect(userMessages(page)).toHaveCount(0);
  await expect(page).not.toHaveURL(/\?t=/);
  await expect(page.locator(".topbar .title")).toHaveText("New chat");
  await expect(sidebarThread(page, text)).toBeVisible();
  await expect(sidebarThread(page, text)).not.toHaveClass(/active/);
});

test("deleting a conversation asks first", async ({ page }) => {
  await open(page);
  const text = `to be deleted ${unique()}`;
  await ask(page, text);
  const remove = await deleteButton(page, text);

  page.once("dialog", (dialog) => {
    expect(dialog.message()).toBe(`Delete "${text}"?`);
    void dialog.dismiss();
  });
  await remove.click();
  await expect(sidebarThread(page, text)).toBeVisible();
  await expect(userMessages(page)).toHaveText([text]);

  page.once("dialog", (dialog) => void dialog.accept());
  await remove.click();
  await expect(sidebarThread(page, text)).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Standard" })).toBeVisible();
  await expect(page).not.toHaveURL(/\?t=/);

  await page.reload();
  await expect(page.getByRole("button", { name: "New chat", exact: true })).toBeVisible();
  await expect(sidebarThread(page, text)).toHaveCount(0);
});

test("deleting another conversation keeps the open one", async ({ page }) => {
  await open(page);
  const other = `other ${unique()}`;
  const kept = `kept ${unique()}`;
  await ask(page, other);
  await newChat(page);
  await ask(page, kept);

  page.once("dialog", (dialog) => void dialog.accept());
  await (await deleteButton(page, other)).click();
  await expect(sidebarThread(page, other)).toHaveCount(0);
  await expect(userMessages(page)).toHaveText([kept]);
  await expect(sidebarThread(page, kept)).toHaveClass(/active/);
});

test("a conversation that is still answering can't be deleted; the message can be dismissed", async ({ page }) => {
  await open(page);
  const text = `busy ${unique()}`;
  await ask(page, text);
  await send(page, "!slow");
  await expect(answers(page).last()).toContainText("tick 1");

  page.once("dialog", (dialog) => void dialog.accept());
  await (await deleteButton(page, text)).click();
  const banner = page.locator(".error-banner");
  await expect(banner).toContainText("conversation is still answering");
  await banner.getByRole("button", { name: "Dismiss" }).click();
  await expect(banner).toHaveCount(0);

  await expect(sidebarThread(page, text)).toBeVisible();

  await stopButton(page).click();
  await finished(page);
});

test("a new chat can use another recipe, and the conversation keeps it", async ({ page }) => {
  await open(page);
  await chooseRecipe(page, "coder");
  await expect(page.getByRole("heading", { name: "Coder" })).toBeVisible();
  await expect(page.getByText("Works on the test project.")).toBeVisible();
  await expect(page.locator(".topbar .badge")).toHaveText(["brain", "files", "shell"]);

  const text = `for the coder ${unique()}`;
  await ask(page, text);
  await expect(sidebarThread(page, text).locator(".thread-meta")).toContainText("Coder ·");
  await expect(page.locator(".topbar .recipe-name")).toHaveText("Coder");

  // The recipe picker is for the next new chat; the open conversation stays a Coder one.
  await chooseRecipe(page, "standard");
  await expect(page.locator(".topbar .recipe-name")).toHaveText("Coder");
  await page.reload();
  await expect(page.locator(".topbar .recipe-name")).toHaveText("Coder");
  await expect(page.locator(".topbar .badge")).toHaveText(["brain", "files", "shell"]);
});

test("a link to a conversation that doesn't exist says so", async ({ page }) => {
  await open(page, "/?t=000000000000");
  await expect(page.locator(".error-banner")).toContainText("unknown thread");
  await expect(userMessages(page)).toHaveCount(0);
});
