import { expect, test, type Page } from "@playwright/test";
import {
  answers,
  ask,
  composer,
  expectNoViolations,
  fileExists,
  finished,
  open,
  send,
  sidebarThread,
  stackFile,
  toolMessage,
  unique,
  userMessages,
  vaultFiles,
} from "./helpers";

// Files attached to a message: every model reads a document's text, images go along as images.

const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);
const pending = (page: Page) => page.locator(".attachments.pending .attachment");
const sendButton = (page: Page) => page.getByRole("button", { name: "Send", exact: true });

/** Picks files with the paperclip button's file dialog. */
async function attach(page: Page, ...files: { name: string; mimeType: string; buffer: Buffer }[]) {
  const before = await pending(page).count();
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: "Attach files" }).click();
  await (await chooser).setFiles(files);
  await expect(pending(page)).toHaveCount(before + files.length);
  await expect(page.locator(".attachment.uploading")).toHaveCount(0);
}

const textFile = (name: string, text: string) => ({ name, mimeType: "text/plain", buffer: Buffer.from(text) });

test("a document goes to the model as text", async ({ page }) => {
  await open(page);
  const word = unique();
  await attach(page, textFile(`rules-${word}.md`, `# Rules\n\nHard pity at 90 (${word}).\n`));
  await expect(pending(page)).toContainText(`rules-${word}.md`);
  await expect(pending(page)).toContainText(/\d+ B/);
  await expectNoViolations(page);

  await ask(page, "What does it say?\n!attachments");
  await expect(pending(page)).toHaveCount(0); // the message box is empty again
  const message = userMessages(page).last();
  await expect(message.getByRole("list", { name: "Attached files" })).toContainText(`rules-${word}.md`);
  await expect(message.locator(".bubble")).toContainText("What does it say?");
  const answer = answers(page).last();
  await expect(answer).toContainText(`files: rules-${word}.md`);
  await expect(answer).toContainText(`text of rules-${word}.md: # Rules Hard pity at 90 (${word}).`);
  await expect(answer).toContainText("images: 0");

  // The file stays with the conversation.
  await page.reload();
  await expect(userMessages(page).last().getByRole("list", { name: "Attached files" })).toContainText(
    `rules-${word}.md`,
  );
});

test("an image goes to the model as an image", async ({ page }) => {
  await open(page);
  await attach(page, { name: "shot.png", mimeType: "image/png", buffer: PNG });
  await expect(pending(page)).toContainText("Image");
  await ask(page, "!attachments");
  await expect(answers(page).last()).toContainText("files: shot.png");
  await expect(answers(page).last()).toContainText("images: 1");
});

test("an image is shown in the conversation and opens whole", async ({ page }) => {
  await open(page);
  await attach(page, { name: "shot.png", mimeType: "image/png", buffer: PNG }, textFile("notes.txt", "words"));
  await expect(pending(page).first().locator("img.attachment-peek")).toHaveAttribute("src", /^data:image\//);
  await ask(page, "!attachments");

  // The image itself, the document by its name.
  const files = userMessages(page).last().locator(".attachment");
  await expect(files).toHaveCount(2);
  const thumb = files.first().getByRole("button", { name: "Open image shot.png" });
  await expect(thumb.getByRole("img", { name: "shot.png" })).toHaveAttribute("src", /^data:image\//);
  await expect(files.last()).toContainText("notes.txt");
  await expect(files.last().locator("img")).toHaveCount(0);
  // It is really drawn: the page's content policy lets it through.
  expect(await thumb.locator("img").evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth)).toBe(1);
  await expectNoViolations(page);

  await thumb.click();
  const viewer = page.getByRole("dialog", { name: "shot.png" });
  await expect(viewer.getByRole("img", { name: "shot.png" })).toHaveAttribute("src", /^data:image\/png/);
  await expect(viewer).toContainText("shot.png · 70 B");
  await page.keyboard.press("Escape");
  await expect(viewer).toHaveCount(0);

  // Still shown after a reload, loaded with the token.
  await page.reload();
  await expect(userMessages(page).last().getByRole("img", { name: "shot.png" })).toHaveAttribute(
    "src",
    /^data:image\//,
  );
});

test("several files at once, one taken out again before sending", async ({ page }) => {
  await open(page);
  await attach(page, textFile("keep.txt", "kept"), textFile("drop.txt", "dropped"), {
    name: "data.bin",
    mimeType: "application/octet-stream",
    buffer: Buffer.from([0, 1, 2, 3]),
  });
  await expect(pending(page).filter({ hasText: "data.bin" })).toContainText("no readable text");
  await page.getByRole("button", { name: "Remove drop.txt" }).click();
  await expect(pending(page)).toHaveCount(2);

  await ask(page, "!attachments");
  const answer = answers(page).last();
  await expect(answer).toContainText("files: keep.txt, data.bin");
  await expect(answer).toContainText("text of keep.txt: kept");
  await expect(answer).not.toContainText("drop.txt");
  await expect(userMessages(page).last().locator(".attachment")).toHaveCount(2);
});

test("a file can be sent without a message, and names the conversation", async ({ page }) => {
  await open(page);
  await expect(sendButton(page)).toBeDisabled();
  const name = `only-${unique()}.txt`;
  await attach(page, textFile(name, "just the file"));
  await expect(sendButton(page)).toBeEnabled();
  await sendButton(page).click();
  await finished(page);
  await expect(userMessages(page).last().locator(".attachment")).toContainText(name);
  await expect(userMessages(page).last().locator(".bubble")).toHaveCount(0);
  await expect(sidebarThread(page, name)).toBeVisible();
});

test("a file that can't be used says why and is not sent", async ({ page }) => {
  await open(page);
  await attach(page, textFile("empty.txt", ""));
  const chip = pending(page).filter({ hasText: "empty.txt" });
  await expect(chip).toHaveClass(/failed/);
  await expect(chip.getByRole("alert")).toHaveText("the file is empty");
  await expect(sendButton(page)).toBeDisabled();

  await ask(page, "!attachments");
  await expect(answers(page).last()).toContainText("files: none");
});

test("files can be dropped on the message box", async ({ page }) => {
  await open(page);
  const data = await page.evaluateHandle(() => {
    const transfer = new DataTransfer();
    transfer.items.add(new File(["dropped in"], "dropped.txt", { type: "text/plain" }));
    return transfer;
  });
  await page.dispatchEvent(".composer-box", "dragover", { dataTransfer: data });
  await expect(page.locator(".composer-box")).toHaveClass(/dropping/);
  await page.dispatchEvent(".composer-box", "drop", { dataTransfer: data });
  await expect(page.locator(".composer-box")).not.toHaveClass(/dropping/);
  await expect(pending(page)).toContainText("dropped.txt");
  await expect(page.locator(".attachment.uploading")).toHaveCount(0);
  await ask(page, "!attachments");
  await expect(answers(page).last()).toContainText("text of dropped.txt: dropped in");
});

test("a pasted file is attached instead of pasted as text", async ({ page }) => {
  await open(page);
  await composer(page).focus();
  await page.evaluate(() => {
    const transfer = new DataTransfer();
    transfer.items.add(new File(["from the clipboard"], "pasted.txt", { type: "text/plain" }));
    document.activeElement!.dispatchEvent(new ClipboardEvent("paste", { clipboardData: transfer, bubbles: true }));
  });
  await expect(pending(page)).toContainText("pasted.txt");
  await expect(composer(page)).toHaveValue("");
});

test("a long document is read in slices in later messages", async ({ page }) => {
  await open(page);
  const body = "0123456789".repeat(4500); // 45,000 characters: more than a message shows
  await attach(page, textFile("long.txt", body));
  await ask(page, "!attachments");
  await expect(answers(page).last()).toContainText("read_attachment: yes");

  await ask(page, toolMessage("read_attachment", { name: "long.txt", start: 40000, max_chars: 10 }));
  await expect(answers(page).last()).toContainText(
    "Tool said: [long.txt: characters 40000-40010 of 45001; continue with start 40010]",
  );
  await ask(page, toolMessage("read_attachment", { name: "other.txt" }));
  await expect(answers(page).last()).toContainText("no attached file named 'other.txt'; attached: long.txt");
});

test("the agent can file an attached document into the brain", async ({ page }) => {
  await open(page);
  const word = unique();
  const name = `contract-${word}.md`;
  const uploaded = page.waitForResponse((r) => r.url().includes("/api/uploads") && r.request().method() === "POST");
  await attach(page, textFile(name, `# Contract ${word}\n\nSigned on 2026-12-01.\n`));
  const { id } = await (await uploaded).json();

  await send(page, `Keep this.\n${toolMessage("add_source", { file: stackFile("harness", "uploads", id, name) })}`);
  await finished(page);
  await expect(answers(page).last()).toContainText(`Tool said: added`);
  await expect(answers(page).last()).toContainText(`contract-${word}`);
  const original = vaultFiles("sources").find((f) => f.endsWith(`contract-${word}/original.md`));
  expect(original && fileExists(original)).toBe(true);
});

test("a file that was not sent is gone from the server once it is removed", async ({ page }) => {
  await open(page);
  const uploaded = page.waitForResponse((r) => r.url().includes("/api/uploads") && r.request().method() === "POST");
  await attach(page, textFile("temp.txt", "temporary"));
  const { id } = await (await uploaded).json();
  expect(fileExists(stackFile("harness", "uploads", id, "temp.txt"))).toBe(true);
  const removed = page.waitForResponse((r) => r.url().endsWith(`/api/uploads/${id}`));
  await page.getByRole("button", { name: "Remove temp.txt" }).click();
  expect((await removed).status()).toBe(200);
  expect(fileExists(stackFile("harness", "uploads", id, "temp.txt"))).toBe(false);
});
