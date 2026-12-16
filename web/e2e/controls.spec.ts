import { expect, test } from "@playwright/test";
import {
  accessButton,
  answers,
  ask,
  chooseModel,
  chooseRecipe,
  closeAccess,
  blockedProvider,
  closeModels,
  expectModel,
  modelMenu,
  newChat,
  open,
  openAccess,
  openModels,
  providerGroup,
  setAccess,
  thinkingPicker,
  toggleTool,
  unique,
  usageLines,
  workspaceFile,
} from "./helpers";

test("the model menu lists every provider with its models, and what can't be used says why", async ({ page }) => {
  await open(page);
  await expectModel(page, "scripted::scripted-1");
  await openModels(page);

  // Models the server reports itself, and models listed in the settings. The chosen one is ticked.
  await expect(providerGroup(page, "Scripted")).toHaveText(["Default model", "scripted-1", "scripted-2"]);
  await expect(providerGroup(page, "Scripted").nth(1)).toHaveAttribute("aria-checked", "true");
  await expect(providerGroup(page, "Second")).toHaveText(["Default model", "second-a", "second-b"]);

  // No API key: listed apart with the reason, and nothing in it to pick.
  await expect(blockedProvider(page, "Claude API")).toContainText("needs E2E_NO_SUCH_KEY");
  await expect(providerGroup(page, "Claude API")).toHaveCount(0);

  // Escape and a click outside both close it.
  await closeModels(page);
  await openModels(page);
  await page.locator(".topbar").click();
  await expect(modelMenu(page)).toHaveCount(0);
});

test("the chosen model answers, in a new chat and after changing it mid-conversation", async ({ page }) => {
  await open(page);
  await chooseModel(page, "scripted::scripted-2");
  const first = `one ${unique()}`;
  await ask(page, first);
  await expect(answers(page).last()).toHaveText(`Echo from scripted-2: ${first}`);
  await expect(usageLines(page).last()).toContainText("scripted-2 ·");
  await expectModel(page, "scripted::scripted-2");

  await chooseModel(page, "scripted::scripted-1");
  await expectModel(page, "scripted::scripted-1");
  const second = `two ${unique()}`;
  await ask(page, second);
  await expect(answers(page).last()).toHaveText(`Echo from scripted-1: ${second}`);
  // Same provider: the conversation simply continues, nothing is handed over.
  await expect(page.locator(".notice")).toHaveCount(0);
});

test("switching to another provider hands the earlier conversation to the new model", async ({ page }) => {
  await open(page);
  await ask(page, `the password is swordfish ${unique()}`);
  await chooseModel(page, "second::second-a");
  await ask(page, "!context");

  await expect(page.locator(".notice")).toHaveText([
    "Switched to second · second-a; earlier messages passed along as context.",
  ]);
  await expect(answers(page).last()).toContainText("model: second-a");
  await expect(answers(page).last()).toContainText("earlier-conversation: yes");
  await expect(usageLines(page).last()).toContainText("second-a ·");

  // The next message is a normal one again.
  await ask(page, "!context");
  await expect(page.locator(".notice")).toHaveCount(1);
  await expect(answers(page).last()).toContainText("earlier-conversation: no");
  await expect(answers(page).last()).toContainText("turns: 2");

  // The notice is part of the stored conversation.
  await page.reload();
  await expect(page.locator(".notice")).toHaveCount(1);
});

test("a provider's default model can be chosen", async ({ page }) => {
  await open(page);
  await chooseModel(page, "scripted::");
  const text = `default model ${unique()}`;
  await ask(page, text);
  await expect(answers(page).last()).toHaveText(`Echo from scripted-1: ${text}`);
});

test("a model without thinking levels has no thinking control", async ({ page }) => {
  await open(page);
  await openModels(page);
  await expect(modelMenu(page)).toBeVisible();
  await expect(thinkingPicker(page)).toHaveCount(0);
});

test("model and access are kept with the conversation", async ({ page }) => {
  await open(page);
  await ask(page, `settings ${unique()}`);
  await chooseModel(page, "second::second-b");
  await setAccess(page, "Full auto");
  await expect(accessButton(page)).toHaveText("Full auto · brain, web");

  await page.reload();
  await expectModel(page, "second::second-b");
  await expect(accessButton(page)).toHaveText("Full auto · brain, web");

  // A new chat starts from the recipe's own settings again.
  await newChat(page);
  await expectModel(page, "scripted::scripted-1");
  await expect(accessButton(page)).toHaveText("Ask before changes · brain, web");
});

test("the access panel explains the three modes and closes on a click outside", async ({ page }) => {
  await open(page);
  await expect(accessButton(page)).toHaveAttribute("aria-expanded", "false");
  const panel = await openAccess(page);
  await expect(accessButton(page)).toHaveAttribute("aria-expanded", "true");
  await expect(panel.getByRole("radio", { name: /^Ask before changes/ })).toBeChecked();
  await expect(panel).toContainText("Reads the brain, files and web; changes nothing");
  await expect(panel).toContainText("Writes and commands wait for your approval");
  await expect(panel).toContainText("No approvals: writes files and runs commands on its own");
  await expect(panel.getByRole("checkbox", { name: /^Brain/ })).toBeChecked();
  await expect(panel.getByRole("checkbox", { name: /^Brain/ })).toBeDisabled();

  await closeAccess(page);
  await expect(accessButton(page)).toHaveAttribute("aria-expanded", "false");

  // The button toggles as well.
  await accessButton(page).click();
  await expect(panel).toBeVisible();
  await accessButton(page).click();
  await expect(panel).toBeHidden();
});

test("read only takes the writing tools away from the agent", async ({ page }) => {
  await open(page);
  await ask(page, "!context");
  await expect(answers(page).last()).toContainText("read-only: no");
  await expect(answers(page).last()).toContainText("write_note");

  await newChat(page);
  await setAccess(page, "Read only");
  await expect(accessButton(page)).toHaveText("Read only · brain, web");
  await ask(page, "!context");
  await expect(answers(page).last()).toContainText("read-only: yes");
  await expect(answers(page).last()).toContainText("read_note");
  await expect(answers(page).last()).not.toContainText("write_note");
  await expect(answers(page).last()).not.toContainText("edit_note");
});

test("changing access mid-conversation is shown and told to the agent", async ({ page }) => {
  await open(page);
  await ask(page, `before ${unique()}`);
  await setAccess(page, "Read only");
  await ask(page, "!context");
  await expect(page.locator(".notice")).toHaveText(["Access changed for this conversation."]);
  await expect(answers(page).last()).toContainText("access-note: yes");
  await expect(answers(page).last()).not.toContainText("write_note");

  await ask(page, "!context");
  await expect(page.locator(".notice")).toHaveCount(1);
  await expect(answers(page).last()).toContainText("access-note: no");
});

test("the web tool can be switched off and on", async ({ page }) => {
  await open(page);
  const panel = await openAccess(page);
  await toggleTool(panel, "Web", false);
  await expect(accessButton(page)).toHaveText("Ask before changes · brain");
  await closeAccess(page);
  await ask(page, "!context");
  await expect(answers(page).last()).not.toContainText("web_fetch");

  await openAccess(page);
  await toggleTool(panel, "Web", true);
  await expect(accessButton(page)).toHaveText("Ask before changes · brain, web");
  await closeAccess(page);
  await ask(page, "!context");
  await expect(answers(page).last()).toContainText("web_fetch");
});

test("files and shell are only offered to recipes with project folders", async ({ page }) => {
  await open(page);
  let panel = await openAccess(page);
  for (const tool of ["Files", "Shell"]) {
    const box = panel.getByRole("checkbox", { name: new RegExp(`^${tool}`) });
    await expect(box).toBeDisabled();
    await expect(box).not.toBeChecked();
  }
  await expect(panel.getByText("This recipe has no project folders")).toHaveCount(2);
  await closeAccess(page);

  await chooseRecipe(page, "coder");
  await expect(accessButton(page)).toHaveText("Ask before changes · brain, files, shell");
  panel = await openAccess(page);
  await expect(panel.getByRole("checkbox", { name: /^Files/ })).toBeChecked();
  await expect(panel.getByRole("checkbox", { name: /^Shell/ })).toBeChecked();
  await expect(panel).toContainText(workspaceFile("").replace(/\/$/, ""));
  await expect(panel.getByRole("checkbox", { name: /^Web/ })).not.toBeChecked();

  // Without Files and Shell the agent is left with the brain only.
  await toggleTool(panel, "Files", false);
  await toggleTool(panel, "Shell", false);
  await expect(accessButton(page)).toHaveText("Ask before changes · brain");
  await closeAccess(page);
  await ask(page, "!context");
  await expect(answers(page).last()).not.toContainText("fs_read");
  await expect(answers(page).last()).not.toContainText("run_command");
  await expect(answers(page).last()).toContainText("read_note");
});
