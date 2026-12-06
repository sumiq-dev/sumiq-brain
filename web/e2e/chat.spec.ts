import { expect, test } from "@playwright/test";
import {
  answers,
  ask,
  composer,
  finished,
  open,
  send,
  sidebarThread,
  stopButton,
  unique,
  usageLines,
  userMessages,
  working,
} from "./helpers";

test("a new chat says which agent it is and what it may use", async ({ page }) => {
  await open(page);
  await expect(page.getByRole("heading", { name: "Standard" })).toBeVisible();
  await expect(
    page.getByText("Chat with the default model. Full brain access, web on, no files or commands."),
  ).toBeVisible();
  await expect(page.locator(".topbar .title")).toHaveText("New chat");
  await expect(page.locator(".topbar .badge")).toHaveText(["brain", "web"]);
  await expect(page.getByRole("button", { name: "Send", exact: true })).toBeDisabled();
});

test("a message sent with Enter is answered, and the conversation gets a title and a link", async ({ page }) => {
  await open(page);
  const text = `hello ${unique()}`;
  await send(page, text);

  await expect(userMessages(page)).toHaveText([text]);
  await finished(page);
  await expect(answers(page)).toHaveText([`Echo from scripted-1: ${text}`]);
  await expect(usageLines(page)).toHaveText(["scripted-1 · 1.2k in / 56 out"]);
  await expect(composer(page)).toHaveValue("");
  await expect(page.getByRole("heading", { name: "Standard" })).toHaveCount(0);

  await expect(page.locator(".topbar .title")).toHaveText(text);
  await expect(sidebarThread(page, text)).toHaveClass(/active/);
  await expect(sidebarThread(page, text).locator(".thread-meta")).toContainText("Standard ·");
  await expect(page).toHaveURL(/\?t=[0-9a-f]{12}$/);
});

test("the Send button sends too, and is only active when there is text", async ({ page }) => {
  await open(page);
  const sendButton = page.getByRole("button", { name: "Send", exact: true });
  await composer(page).fill("   ");
  await expect(sendButton).toBeDisabled();
  const text = `by button ${unique()}`;
  await composer(page).fill(text);
  await sendButton.click();
  await expect(userMessages(page)).toHaveText([text]);
  await finished(page);
  await expect(answers(page)).toHaveText([`Echo from scripted-1: ${text}`]);
});

test("Shift+Enter starts a new line instead of sending", async ({ page }) => {
  await open(page);
  const last = `second line ${unique()}`;
  await composer(page).pressSequentially("first line");
  await composer(page).press("Shift+Enter");
  await composer(page).pressSequentially(last);
  await expect(composer(page)).toHaveValue(`first line\n${last}`);
  await expect(userMessages(page)).toHaveCount(0);

  await composer(page).press("Enter");
  await expect(userMessages(page)).toHaveCount(1);
  await expect(userMessages(page).first()).toContainText("first line");
  await expect(userMessages(page).first()).toContainText(last);
  await finished(page);
  await expect(answers(page)).toHaveText([`Echo from scripted-1: ${last}`]);
});

test("the model gets the whole conversation with every new message", async ({ page }) => {
  await open(page);
  await ask(page, `first ${unique()}`);
  await ask(page, `second ${unique()}`);
  await ask(page, "!context");
  await expect(userMessages(page)).toHaveCount(3);
  await expect(answers(page).last()).toContainText("turns: 3");
  await expect(usageLines(page)).toHaveCount(3);
});

test("a conversation is still there after a reload and opens from its link", async ({ page, context }) => {
  await open(page);
  const text = `remember me ${unique()}`;
  await ask(page, text);
  const url = page.url();

  await page.reload();
  await expect(userMessages(page)).toHaveText([text]);
  await expect(answers(page)).toHaveText([`Echo from scripted-1: ${text}`]);
  await expect(usageLines(page)).toHaveText(["scripted-1 · 1.2k in / 56 out"]);
  await expect(page.locator(".topbar .title")).toHaveText(text);

  const other = await context.newPage();
  await open(other, url);
  await expect(userMessages(other)).toHaveText([text]);
  await expect(answers(other)).toHaveText([`Echo from scripted-1: ${text}`]);
});

test("answers are shown as formatted text, with safe links and note links", async ({ page }) => {
  await open(page);
  await ask(page, "!markdown");
  const answer = answers(page).last();
  await expect(answer.getByRole("heading", { name: "Findings" })).toBeVisible();
  await expect(answer.getByRole("cell", { name: "90 pulls" })).toBeVisible();
  await expect(answer.getByRole("columnheader", { name: "Item" })).toBeVisible();

  const link = answer.getByRole("link", { name: "the docs" });
  await expect(link).toHaveAttribute("href", "https://example.com/docs");
  await expect(link).toHaveAttribute("target", "_blank");
  await expect(link).toHaveAttribute("rel", /noopener/);

  await expect(answer.locator(".note-chip")).toHaveText(["gacha-rates", "the art note"]);
  await expect(answer.locator(".note-chip").last()).toHaveAttribute("title", "projects/game/art");
  await expect(answer).not.toContainText("[[");
});

test("text a user types is never run as markup", async ({ page }) => {
  await open(page);
  const text = `<img src=x onerror="window.hacked=1"> ${unique()}`;
  await ask(page, text);
  await expect(userMessages(page).first()).toHaveText(text);
  await expect(page.locator(".conversation img")).toHaveCount(0);
  expect(await page.evaluate(() => (window as { hacked?: number }).hacked)).toBeUndefined();
});

test("a model error is shown in the conversation, and the next message works again", async ({ page }) => {
  await open(page);
  await ask(page, "!fail");
  await expect(page.locator(".error-box")).toContainText("scripted failure");
  await expect(answers(page)).toHaveCount(0);

  const text = `after the error ${unique()}`;
  await ask(page, text);
  await expect(answers(page).last()).toHaveText(`Echo from scripted-1: ${text}`);

  // The error is part of the stored conversation.
  await page.reload();
  await expect(page.locator(".error-box")).toContainText("scripted failure");
});

test("a running answer shows progress, blocks sending and can be stopped", async ({ page }) => {
  await open(page);
  await send(page, "!slow");
  await expect(working(page)).toBeVisible();
  await expect(composer(page)).toHaveAttribute("placeholder", "Answering…");
  await expect(page.getByRole("button", { name: "Send", exact: true })).toHaveCount(0);
  await expect(answers(page).last()).toContainText("tick 2");

  // Enter does nothing while the answer is being written; what was typed stays in the box.
  await composer(page).fill("not yet");
  await composer(page).press("Enter");
  await expect(composer(page)).toHaveValue("not yet");
  await expect(userMessages(page)).toHaveCount(1);

  await stopButton(page).click();
  await finished(page);
  await expect(usageLines(page).last()).toContainText("cancelled");
  await expect(answers(page).last()).not.toContainText("tick 40");

  // After stopping, the conversation goes on.
  await composer(page).press("Enter");
  await expect(userMessages(page)).toHaveCount(2);
  await finished(page);
  await expect(answers(page).last()).toHaveText("Echo from scripted-1: not yet");
});

test("a reload during an answer picks the answer up where it is", async ({ page }) => {
  await open(page);
  await send(page, "!slow");
  await expect(answers(page).last()).toContainText("tick 3");

  await page.reload();
  await expect(working(page)).toBeVisible();
  await expect(stopButton(page)).toBeVisible();
  await expect(userMessages(page)).toHaveText(["!slow"]);
  await finished(page);
  await expect(answers(page)).toHaveCount(1);
  const text = (await answers(page).last().innerText()).trim();
  expect(text).toBe(Array.from({ length: 40 }, (_, n) => `tick ${n + 1}`).join(" "));
});
