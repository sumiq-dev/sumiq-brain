import { existsSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { expect, type Locator, type Page } from "@playwright/test";

/** The access token of the test stack (see e2e/stack/server.py). */
export const TOKEN = "e2e-token";

// What the test stack keeps on disk: the brain, the coder recipe's project folder, the fake CLIs' state.
const STACK = path.join(import.meta.dirname, ".stack");
export const workspaceFile = (name: string) => path.join(STACK, "workspace", name);
export const vaultFile = (name: string) => path.join(STACK, "vault", name);
/** Any file of the test stack, e.g. an upload under harness/uploads. */
export const stackFile = (...parts: string[]) => path.join(STACK, ...parts);
/** Every file under a folder of the brain, as full paths. */
export const vaultFiles = (folder: string): string[] => {
  const root = vaultFile(folder);
  if (!existsSync(root)) return [];
  return readdirSync(root, { recursive: true, encoding: "utf8" }).map((f) => path.join(root, f));
};
export const fileExists = (file: string) => existsSync(file);
export const fileText = (file: string) => readFileSync(file, "utf8");

/** Plays the user entering the device code on OpenAI's page (see e2e/stack/fake_codex.py). */
export const approveCodexDevice = () => writeFileSync(path.join(STACK, "cli", "codex.approve"), "");
/** The user entered the one-time code on GitHub's page (see e2e/stack/fake_gh.py). */
export const approveGithubDevice = () => writeFileSync(path.join(STACK, "cli", "github.approve"), "");

/** A short random word, so every test recognizes its own messages and files on the shared server. */
export const unique = () => Math.random().toString(36).slice(2, 8);

/** Opens the app already signed in. */
export async function open(page: Page, url = "/") {
  await page.addInitScript((token) => {
    localStorage.setItem("ai-brain-token", token);
    sessionStorage.setItem("ai-brain-entered", "1"); // the brain's loading screen has its own test
  }, TOKEN);
  await page.goto(url);
  // The controls show up once the recipes are loaded: from then on a message goes to the right agent.
  await expect(modelPicker(page)).toBeVisible();
}

export const composer = (page: Page) => page.getByPlaceholder(/^(Message|Answering)/);
export const userMessages = (page: Page) => page.locator(".msg.user");
export const answers = (page: Page) => page.locator(".msg.assistant");
export const usageLines = (page: Page) => page.locator(".usage");
export const working = (page: Page) => page.getByText("Working…");

/** Types a message and sends it with Enter. */
export async function send(page: Page, text: string) {
  await composer(page).fill(text);
  await composer(page).press("Enter");
}

/** Waits until the answer that is being written is complete. */
export async function finished(page: Page) {
  await expect(page.getByRole("button", { name: "Send", exact: true })).toBeVisible({ timeout: 20_000 });
  await expect(working(page)).toHaveCount(0);
}

/** Sends a message and waits for the complete answer. */
export async function ask(page: Page, text: string) {
  const before = await userMessages(page).count();
  await send(page, text);
  await expect(userMessages(page)).toHaveCount(before + 1);
  await finished(page);
}

/** Leaves the open conversation for an empty new chat. */
export async function newChat(page: Page) {
  await page.getByRole("button", { name: "New chat", exact: true }).click();
  await expect(userMessages(page)).toHaveCount(0);
  await expect(page.locator(".topbar .title")).toHaveText("New chat");
}

/** The button that deletes a conversation; it shows when the pointer is on the conversation. */
export async function deleteButton(page: Page, title: string): Promise<Locator> {
  await sidebarThread(page, title).hover();
  return sidebarThread(page, title).getByRole("button", { name: "Delete conversation" });
}

export const stopButton = (page: Page) => page.getByRole("button", { name: "Stop", exact: true });

/** Starts a new chat with another recipe than the standard one. */
export async function chooseRecipe(page: Page, id: string) {
  await page.getByLabel("Agent recipe").selectOption(id);
}

/** The scripted model calls this tool when it reads the message. */
export const toolMessage = (name: string, args: Record<string, unknown>) => `!tool ${name} ${JSON.stringify(args)}`;

export const sidebarThread = (page: Page, title: string) => page.locator(".thread").filter({ hasText: title });
export const toolCard = (page: Page, label: string) => page.locator(".tool-card").filter({ hasText: label });
export const approvalCard = (page: Page) => page.locator(".approval");

// ---------- chat controls ----------

export const modelPicker = (page: Page) => page.getByRole("button", { name: /^Model: / });
export const modelMenu = (page: Page) => page.getByRole("menu", { name: "Model" });
export const thinkingPicker = (page: Page) => modelMenu(page).getByRole("group", { name: "Thinking" });
export const accessButton = (page: Page) => page.locator(".access-button");
/** A provider's models in the open model menu, by the provider's title ("Claude subscription", "Scripted"). */
export const providerGroup = (page: Page, title: string) =>
  modelMenu(page).getByRole("group", { name: title, exact: true }).getByRole("menuitemradio");
/** A provider that can't be used, listed under "Not available" with the reason. */
export const blockedProvider = (page: Page, title: string) =>
  modelMenu(page).getByRole("group", { name: "Not available" }).locator(".menu-item").filter({ hasText: title });

/** Opens the model menu under the message box, if it isn't open yet. */
export async function openModels(page: Page) {
  if ((await modelPicker(page).getAttribute("aria-expanded")) !== "true") await modelPicker(page).click();
  await expect(modelMenu(page)).toBeVisible();
  return modelMenu(page);
}

export async function closeModels(page: Page) {
  await page.keyboard.press("Escape");
  await expect(modelMenu(page)).toHaveCount(0);
}

/** The conversation's model, as "provider::model". */
export const expectModel = (page: Page, value: string) =>
  expect(modelPicker(page)).toHaveAttribute("data-value", value);

/** Picks a model ("provider::model") and waits until the conversation has it. */
export async function chooseModel(page: Page, value: string) {
  const menu = await openModels(page);
  await menu.locator(`[role="menuitemradio"][data-value="${value}"]`).click();
  await expectModel(page, value);
  if (await modelMenu(page).count()) await closeModels(page);
}

/** Sets the thinking level by its label ("Default", "Low", "High", ...) and waits until it is stored. */
export async function chooseThinking(page: Page, label: string) {
  await openModels(page);
  const level = thinkingPicker(page).getByRole("menuitemradio", { name: label, exact: true });
  await level.click();
  await expect(level).toHaveAttribute("aria-checked", "true");
  await closeModels(page);
}

/** Switches a tool (Web, Files, Shell) in the open access panel and waits until it is stored. */
export async function toggleTool(panel: Locator, tool: string, on: boolean) {
  const box = panel.getByRole("checkbox", { name: new RegExp(`^${tool}`) });
  await box.click();
  await expect(box).toBeChecked({ checked: on });
}

/** Opens the access panel under the message box. */
export async function openAccess(page: Page): Promise<Locator> {
  await accessButton(page).click();
  const panel = page.getByRole("dialog", { name: "Access" });
  await expect(panel).toBeVisible();
  return panel;
}

/** Closes the access panel the way a user does: by clicking somewhere else. */
export async function closeAccess(page: Page) {
  await page.locator(".topbar").click();
  await expect(page.getByRole("dialog", { name: "Access" })).toBeHidden();
}

/** Sets the access mode ("Read only", "Ask before changes" or "Full auto") and closes the panel. */
export async function setAccess(page: Page, mode: string) {
  const panel = await openAccess(page);
  // click(), not check(): in an open conversation the choice shows once the server has stored it.
  await panel.getByRole("radio", { name: new RegExp(`^${mode}`) }).click();
  await expect(accessButton(page)).toContainText(mode);
  await closeAccess(page);
}

// ---------- accounts ----------

export async function openAccounts(page: Page): Promise<Locator> {
  await page.getByRole("button", { name: "Accounts" }).click();
  const dialog = page.getByRole("dialog", { name: "Accounts" });
  await expect(dialog).toBeVisible();
  return dialog;
}

export const account = (dialog: Locator, label: string) => dialog.locator("section.account").filter({ hasText: label });

// ---------- accessibility ----------

/** Fails with the list of WCAG 2 A/AA problems axe finds on the page as it is now. */
export async function expectNoViolations(page: Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  const found = results.violations.map(
    (v) => `${v.id}: ${v.help} (${v.nodes.map((n) => `${n.target.join(" ")}: ${n.failureSummary}`).join("; ")})`,
  );
  expect(found).toEqual([]);
}

// ---------- brain map ----------

/** Has the agent write a note into the brain, through a chat. */
export async function writeNote(page: Page, note: { path: string; title: string; summary: string; body: string }) {
  await ask(page, toolMessage("write_note", note));
  await expect(answers(page).last()).toContainText(`saved ${note.path}`);
}

export async function openBrain(page: Page) {
  await page.getByRole("navigation", { name: "Views" }).getByRole("button", { name: "Brain" }).click();
  await expect(page.locator('.hud-scene[data-ready="true"]')).toBeVisible();
}

export const mapNode = (page: Page, id: string) => page.locator(`.hud-node[data-node="${id}"]`);
/** The selected note or folder: its name in large type, bottom left. */
export const callout = (page: Page) => page.locator(".hud-callout");
/** An opened note, on the right. */
export const noteSheet = (page: Page) => page.locator(".hud-note");

// ---------- saved conversations ----------

export const savedState = (page: Page) => page.locator(".saved-state");
export const savedPanel = (page: Page) => page.getByRole("dialog", { name: "Saved to the brain" });

/** The panel behind "In the brain": it opens by itself when the librarian finishes, else with a click. */
export async function openSaved(page: Page): Promise<Locator> {
  await expect(async () => {
    if (!(await savedPanel(page).isVisible())) await savedState(page).click();
    await expect(savedPanel(page)).toBeVisible({ timeout: 1000 });
  }).toPass();
  return savedPanel(page);
}
