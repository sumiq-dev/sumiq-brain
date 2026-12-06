import { expect, request as playwrightRequest, test, type Page } from "@playwright/test";
import {
  account,
  answers,
  approvalCard,
  approveCodexDevice,
  ask,
  chooseModel,
  chooseRecipe,
  fileText,
  finished,
  modelPicker,
  open,
  openAccounts,
  providerGroup,
  send,
  thinkingPicker,
  toolMessage,
  TOKEN,
  unique,
  usageLines,
  workspaceFile,
} from "./helpers";

// Signing in and out changes the one server every test talks to, so these run in order, one at a time.
// The Claude and Codex CLIs are stand-ins (e2e/stack/fake_claude.py, fake_codex.py): no real account is used.
test.describe.configure({ mode: "serial" });

const CLAUDE = "Claude subscription · claude-subscription";
const CHATGPT = "ChatGPT subscription · chatgpt-subscription";
const SIGNED_OUT = " (not signed in: open Accounts)";

test.beforeAll(async ({ baseURL }) => {
  // Start signed out, also when a failed run is tried again.
  const api = await playwrightRequest.newContext({ baseURL, extraHTTPHeaders: { Authorization: `Bearer ${TOKEN}` } });
  for (const kind of ["claude", "codex"]) expect((await api.post(`/api/accounts/${kind}/logout`)).ok()).toBe(true);
  await api.dispose();
});

async function closeAccounts(page: Page) {
  await page.getByRole("dialog", { name: "Accounts" }).getByRole("button", { name: "Close" }).click();
  await expect(page.getByRole("dialog", { name: "Accounts" })).toHaveCount(0);
}

test("both subscriptions start signed out, and their models can't be chosen", async ({ page }) => {
  await open(page);
  await expect(
    providerGroup(page, CLAUDE + SIGNED_OUT)
      .locator("option")
      .first(),
  ).toBeDisabled();
  await expect(
    providerGroup(page, CHATGPT + SIGNED_OUT)
      .locator("option")
      .first(),
  ).toBeDisabled();

  const dialog = await openAccounts(page);
  await expect(dialog).toContainText("this app never stores your credentials");
  for (const label of ["Claude subscription", "ChatGPT subscription"]) {
    await expect(account(dialog, label)).toContainText("Not signed in");
    await expect(account(dialog, label).getByRole("button", { name: "Sign in" })).toBeVisible();
  }

  await closeAccounts(page);
  // A click next to the dialog closes it as well.
  await openAccounts(page);
  await page.locator(".modal-backdrop").click({ position: { x: 5, y: 5 } });
  await expect(page.getByRole("dialog", { name: "Accounts" })).toHaveCount(0);
});

test("Claude: sign in on Anthropic's page, a wrong code is rejected, the right one signs in", async ({ page }) => {
  await open(page);
  const dialog = await openAccounts(page);
  const claude = account(dialog, "Claude subscription");
  await claude.getByRole("button", { name: "Sign in" }).click();

  const link = claude.getByRole("link", { name: "Open Anthropic's sign-in page" });
  await expect(link).toHaveAttribute("href", "https://claude.example/oauth/authorize?code=true&state=e2e");
  await expect(link).toHaveAttribute("target", "_blank");
  await expect(link).toHaveAttribute("rel", /noopener/);
  await expect(claude.getByRole("button", { name: "Cancel" })).toBeVisible();

  const code = claude.getByPlaceholder("Code from Anthropic");
  const submit = claude.getByRole("button", { name: "Sign in" });
  await expect(submit).toBeDisabled();

  await code.fill("wrong-code");
  await submit.click();
  await expect(claude).toContainText("Invalid code. Please make sure the full code was copied.");
  await expect(claude).toContainText("Not signed in");

  await code.fill("good-code");
  await code.press("Enter");
  await expect(claude).toContainText("Signed in.");
  await expect(claude).toContainText("Signed in · me@example.com · max");
  await expect(claude.getByRole("button", { name: "Sign out" })).toBeVisible();
  // The other account is untouched.
  await expect(account(dialog, "ChatGPT subscription")).toContainText("Not signed in");

  // The models are selectable right away, without a reload.
  await closeAccounts(page);
  await expect(providerGroup(page, CLAUDE).locator("option", { hasText: "Opus (latest)" })).toBeEnabled();
  await expect(providerGroup(page, CHATGPT + SIGNED_OUT)).toHaveCount(1);
});

test("the sign-in is still there after a reload", async ({ page }) => {
  await open(page);
  await expect(providerGroup(page, CLAUDE).locator("option").first()).toBeEnabled();
  const dialog = await openAccounts(page);
  await expect(account(dialog, "Claude subscription")).toContainText("Signed in · me@example.com · max");
});

test("chat through the Claude subscription, with a thinking level and one session per conversation", async ({
  page,
}) => {
  await open(page);
  await chooseModel(page, "claude-subscription::opus");
  await expect(thinkingPicker(page).locator("option")).toHaveText([
    "Thinking: default",
    "Thinking: Low",
    "Thinking: Medium",
    "Thinking: High",
    "Thinking: Extra high",
    "Thinking: Max",
  ]);
  await thinkingPicker(page).selectOption("high");

  const first = `hello claude ${unique()}`;
  await ask(page, first);
  await expect(answers(page).last()).toContainText(`Claude here (model opus, effort high, new session): ${first}`);
  await expect(usageLines(page).last()).toHaveText("claude-fake-1 · 2.0k in / 30 out · $0.012 list price");

  // The second message continues the same CLI session; usage is this message's share, not the session total.
  await thinkingPicker(page).selectOption("");
  await expect(thinkingPicker(page)).toHaveValue("");
  await chooseModel(page, "claude-subscription::sonnet");
  const second = `again ${unique()}`;
  await ask(page, second);
  await expect(answers(page).last()).toContainText(
    `Claude here (model sonnet, effort default, resumed session): ${second}`,
  );
  await expect(usageLines(page).last()).toHaveText("claude-fake-1 · 2.0k in / 30 out · $0.012 list price");

  await page.reload();
  await expect(modelPicker(page)).toHaveValue("claude-subscription::sonnet");
  await expect(answers(page)).toHaveCount(2);
});

test("a subscription model uses the same tools and approvals as every other model", async ({ page }) => {
  await open(page);
  await chooseRecipe(page, "coder");
  await chooseModel(page, "claude-subscription::opus");
  const name = `claude-${unique()}.txt`;
  await send(page, toolMessage("fs_write", { path: name, content: "from the subscription" }));

  await expect(approvalCard(page)).toContainText("Approval needed · Write file");
  await approvalCard(page).getByRole("button", { name: "Approve" }).click();
  await finished(page);
  await expect(answers(page).last()).toContainText(`Tool said: created ${workspaceFile(name)}`);
  expect(fileText(workspaceFile(name))).toBe("from the subscription");
});

test("ChatGPT: a started sign-in can be cancelled", async ({ page }) => {
  await open(page);
  const dialog = await openAccounts(page);
  const chatgpt = account(dialog, "ChatGPT subscription");
  await chatgpt.getByRole("button", { name: "Sign in" }).click();
  await expect(chatgpt.locator(".user-code")).toHaveText("ABCD-EFGH1");

  await chatgpt.getByRole("button", { name: "Cancel" }).click();
  await expect(chatgpt).toContainText("Sign-in cancelled.");
  await expect(chatgpt).toContainText("Not signed in");
  await expect(chatgpt.getByRole("button", { name: "Sign in" })).toBeVisible();
  await expect(chatgpt.locator(".user-code")).toHaveCount(0);
});

test("ChatGPT: enter the shown code on OpenAI's page and the dialog notices by itself", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await open(page);
  const dialog = await openAccounts(page);
  const chatgpt = account(dialog, "ChatGPT subscription");
  await chatgpt.getByRole("button", { name: "Sign in" }).click();

  const link = chatgpt.getByRole("link", { name: "https://auth.openai.example/codex/device" });
  await expect(link).toHaveAttribute("target", "_blank");
  await expect(chatgpt.locator(".user-code")).toHaveText("ABCD-EFGH1");
  await expect(chatgpt).toContainText("This window notices by itself when you're done.");
  await chatgpt.getByRole("button", { name: "Copy" }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("ABCD-EFGH1");

  approveCodexDevice(); // the user finishes on OpenAI's page
  await expect(chatgpt).toContainText("Signed in.");
  await expect(chatgpt).toContainText("Signed in · Logged in using ChatGPT");
  await expect(chatgpt.getByRole("button", { name: "Sign out" })).toBeVisible();

  // Its models come from the CLI's own catalog; hidden ones are left out.
  await closeAccounts(page);
  await expect(providerGroup(page, CHATGPT).locator("option")).toHaveText([
    "chatgpt-subscription · default model",
    "GPT Fake",
    "GPT Fake Mini",
  ]);
  await expect(providerGroup(page, CHATGPT).locator("option").nth(1)).toBeEnabled();
});

test("chat through the ChatGPT subscription; thinking levels follow the chosen model", async ({ page }) => {
  await open(page);
  await chooseModel(page, "chatgpt-subscription::gpt-fake-mini");
  await expect(thinkingPicker(page).locator("option")).toHaveText(["Thinking: default", "Thinking: Low"]);
  await chooseModel(page, "chatgpt-subscription::gpt-fake");
  await expect(thinkingPicker(page).locator("option")).toHaveText([
    "Thinking: default",
    "Thinking: Low",
    "Thinking: High",
  ]);
  await thinkingPicker(page).selectOption("high");

  const first = `hello codex ${unique()}`;
  await ask(page, first);
  await expect(answers(page).last()).toContainText(`Codex here (model gpt-fake, effort high, new session): ${first}`);
  await expect(usageLines(page).last()).toHaveText("gpt-fake · 3.0k in / 40 out");

  const second = `again ${unique()}`;
  await ask(page, second);
  await expect(answers(page).last()).toContainText(
    `Codex here (model gpt-fake, effort high, resumed session): ${second}`,
  );
  await expect(usageLines(page).last()).toHaveText("gpt-fake · 3.0k in / 40 out");
});

test("a conversation can move from one subscription to the other", async ({ page }) => {
  await open(page);
  await chooseModel(page, "claude-subscription::opus");
  await ask(page, `started with claude ${unique()}`);
  await chooseModel(page, "chatgpt-subscription::gpt-fake");
  const text = `now codex ${unique()}`;
  await ask(page, text);
  await expect(page.locator(".notice")).toHaveText([
    "Switched to chatgpt-subscription · gpt-fake; earlier messages passed along as context.",
  ]);
  await expect(answers(page).last()).toContainText(`new session): ${text}`);
});

test("signing out asks first, then the models are unavailable and open conversations say why", async ({ page }) => {
  await open(page);
  await chooseModel(page, "claude-subscription::opus");
  await ask(page, `before signing out ${unique()}`);

  const dialog = await openAccounts(page);
  const claude = account(dialog, "Claude subscription");
  page.once("dialog", (confirm) => {
    expect(confirm.message()).toContain("Sign out?");
    void confirm.dismiss();
  });
  await claude.getByRole("button", { name: "Sign out" }).click();
  await expect(claude).toContainText("Signed in · me@example.com · max");

  page.once("dialog", (confirm) => void confirm.accept());
  await claude.getByRole("button", { name: "Sign out" }).click();
  await expect(claude).toContainText("Not signed in");
  await expect(claude.getByRole("button", { name: "Sign in" })).toBeVisible();
  await expect(account(dialog, "ChatGPT subscription")).toContainText("Signed in");
  await closeAccounts(page);
  await expect(
    providerGroup(page, CLAUDE + SIGNED_OUT)
      .locator("option")
      .first(),
  ).toBeDisabled();

  // The conversation that used the subscription explains what to do instead of failing silently.
  await ask(page, "are you still there?");
  await expect(page.locator(".error-box")).toContainText("Claude Code is not signed in: sign in under Accounts");

  // ChatGPT too, so the next run starts clean.
  const again = await openAccounts(page);
  page.once("dialog", (confirm) => void confirm.accept());
  await account(again, "ChatGPT subscription").getByRole("button", { name: "Sign out" }).click();
  await expect(account(again, "ChatGPT subscription")).toContainText("Not signed in");
});
