import { expect, test, type Page } from "@playwright/test";
import {
  answers,
  approvalCard,
  ask,
  chooseRecipe,
  fileExists,
  fileText,
  finished,
  newChat,
  open,
  send,
  setAccess,
  stopButton,
  toolCard,
  toolMessage,
  unique,
  usageLines,
  vaultFile,
  workspaceFile,
} from "./helpers";

/** A new chat with the Coder recipe: files and shell in the test project folder, writes need approval. */
async function openCoder(page: Page) {
  await open(page);
  await chooseRecipe(page, "coder");
  await expect(page.getByRole("heading", { name: "Coder" })).toBeVisible();
}

test("writing a file waits for approval and happens once approved", async ({ page }) => {
  await openCoder(page);
  const name = `approved-${unique()}.txt`;
  await send(page, toolMessage("fs_write", { path: name, content: "written by the agent" }));

  const approval = approvalCard(page);
  await expect(approval).toContainText("Approval needed · Write file");
  await expect(approval).toContainText(`Create ${workspaceFile(name)} (20 characters):`);
  await expect(approval).toContainText("written by the agent");
  await expect(page.getByText("Working…")).toBeVisible();
  expect(fileExists(workspaceFile(name))).toBe(false);

  await approval.getByRole("button", { name: "Approve" }).click();
  await finished(page);
  await expect(approval).toContainText("Approved · Write file");
  await expect(approval.getByRole("button")).toHaveCount(0);
  await expect(answers(page).last()).toContainText(`Tool said: created ${workspaceFile(name)}`);
  expect(fileText(workspaceFile(name))).toBe("written by the agent");

  // The tool call is listed with what was asked and what came back.
  const card = toolCard(page, "Write file");
  await expect(card).toHaveClass(/ok/);
  await expect(card.locator(".tool-arg")).toHaveText(name);
  await expect(card.locator(".tool-body")).toHaveCount(0);
  await card.getByRole("button").click();
  await expect(card.locator(".tool-pre").first()).toContainText('"content": "written by the agent"');
  await expect(card.locator(".tool-pre.output")).toContainText(`created ${workspaceFile(name)}`);
  await card.getByRole("button").click();
  await expect(card.locator(".tool-body")).toHaveCount(0);
});

test("a denied write changes nothing and the agent is told", async ({ page }) => {
  await openCoder(page);
  const name = `denied-${unique()}.txt`;
  await send(page, toolMessage("fs_write", { path: name, content: "should not exist" }));
  await approvalCard(page).getByRole("button", { name: "Deny" }).click();
  await finished(page);

  await expect(approvalCard(page)).toContainText("Denied · Write file");
  await expect(toolCard(page, "Write file")).toHaveClass(/error/);
  await expect(answers(page).last()).toContainText("Tool said: the user denied this action");
  expect(fileExists(workspaceFile(name))).toBe(false);
});

test("replacing a file shows what would change before it is approved", async ({ page }) => {
  await openCoder(page);
  const name = `replace-${unique()}.txt`;
  await setAccess(page, "Full auto");
  await ask(page, toolMessage("fs_write", { path: name, content: "old line\n" }));
  await setAccess(page, "Ask before changes");

  await send(page, toolMessage("fs_edit", { path: name, find: "old line", replace: "new line" }));
  const approval = approvalCard(page);
  await expect(approval).toContainText("Approval needed · Edit file");
  await expect(approval).toContainText("-old line");
  await expect(approval).toContainText("+new line");
  await approval.getByRole("button", { name: "Approve" }).click();
  await finished(page);
  expect(fileText(workspaceFile(name))).toBe("new line\n");
});

test("full auto writes without asking", async ({ page }) => {
  await openCoder(page);
  await setAccess(page, "Full auto");
  const name = `auto-${unique()}.txt`;
  await ask(page, toolMessage("fs_write", { path: name, content: "no questions asked" }));
  await expect(approvalCard(page)).toHaveCount(0);
  await expect(toolCard(page, "Write file")).toHaveClass(/ok/);
  expect(fileText(workspaceFile(name))).toBe("no questions asked");
});

test("read only can read files but has no way to write or run anything", async ({ page }) => {
  await openCoder(page);
  await setAccess(page, "Read only");
  await ask(page, toolMessage("fs_read", { path: "readme.txt" }));
  await expect(answers(page).last()).toContainText("The test project.");

  const name = `readonly-${unique()}.txt`;
  await ask(page, toolMessage("fs_write", { path: name, content: "nope" }));
  await expect(approvalCard(page)).toHaveCount(0);
  await expect(answers(page).last()).toContainText("tool 'fs_write' is not available to this agent");
  expect(fileExists(workspaceFile(name))).toBe(false);

  await ask(page, toolMessage("run_command", { command: `touch ${name}` }));
  await expect(answers(page).last()).toContainText("tool 'run_command' is not available to this agent");
  expect(fileExists(workspaceFile(name))).toBe(false);
});

test("shell commands wait for approval unless they are on the recipe's allowlist", async ({ page }) => {
  await openCoder(page);
  const word = unique();
  await ask(page, toolMessage("run_command", { command: `echo allowed ${word}` }));
  await expect(approvalCard(page)).toHaveCount(0);
  await expect(answers(page).last()).toContainText("exit code 0");
  await expect(answers(page).last()).toContainText(`allowed ${word}`);
  await expect(toolCard(page, "Run command").locator(".tool-arg")).toHaveText(`echo allowed ${word}`);

  // The same allowed command with a redirect is a different thing: it needs a yes.
  const name = `shell-${word}.txt`;
  await send(page, toolMessage("run_command", { command: `echo allowed ${word} > ${name}` }));
  const approval = approvalCard(page);
  await expect(approval).toContainText("Approval needed · Run command");
  await expect(approval).toContainText(`$ echo allowed ${word} > ${name}`);
  expect(fileExists(workspaceFile(name))).toBe(false);
  await approval.getByRole("button", { name: "Approve" }).click();
  await finished(page);
  expect(fileText(workspaceFile(name)).trim()).toBe(`allowed ${word}`);
});

test("files outside the project folder and secrets are refused", async ({ page }) => {
  await openCoder(page);
  await ask(page, toolMessage("fs_read", { path: "/etc/hostname" }));
  await expect(answers(page).last()).toContainText("is outside the workspace folders");
  await ask(page, toolMessage("fs_read", { path: "../vault/index.md" }));
  await expect(answers(page).last()).toContainText("is outside the workspace folders");
  await ask(page, toolMessage("fs_read", { path: ".env" }));
  await expect(answers(page).last()).toContainText("looks like a secret");
  await expect(toolCard(page, "Read file")).toHaveCount(3);
  for (const card of await toolCard(page, "Read file").all()) await expect(card).toHaveClass(/error/);
});

test("several tool calls in one answer are each shown", async ({ page }) => {
  await openCoder(page);
  await ask(
    page,
    [
      toolMessage("fs_list", {}),
      toolMessage("fs_read", { path: "readme.txt" }),
      toolMessage("fs_search", { pattern: "test project" }),
    ].join("\n"),
  );
  await expect(page.locator(".tool-card .tool-name")).toHaveText(["List files", "Read file", "Search files"]);
  await expect(page.locator(".tool-card.ok")).toHaveCount(3);
  await expect(usageLines(page)).toHaveCount(1);
});

test("an approval that is waiting is still there after a reload", async ({ page }) => {
  await openCoder(page);
  const name = `reload-${unique()}.txt`;
  await send(page, toolMessage("fs_write", { path: name, content: "after the reload" }));
  await expect(approvalCard(page)).toContainText("Approval needed");

  await page.reload();
  await expect(approvalCard(page)).toContainText("Approval needed · Write file");
  await expect(stopButton(page)).toBeVisible();
  await approvalCard(page).getByRole("button", { name: "Approve" }).click();
  await finished(page);
  expect(fileText(workspaceFile(name))).toBe("after the reload");
});

test("stopping while an approval is waiting cancels the action", async ({ page }) => {
  await openCoder(page);
  const name = `stopped-${unique()}.txt`;
  await send(page, toolMessage("fs_write", { path: name, content: "never written" }));
  await expect(approvalCard(page)).toContainText("Approval needed");
  await stopButton(page).click();
  await finished(page);
  await expect(approvalCard(page)).toContainText("Denied · Write file");
  await expect(usageLines(page).last()).toContainText("cancelled");
  expect(fileExists(workspaceFile(name))).toBe(false);
});

test("the agent writes a note into the brain and finds it again in another conversation", async ({ page }) => {
  await open(page);
  const word = unique();
  const note = `e2e-${word}`;
  await ask(
    page,
    toolMessage("write_note", {
      path: `projects/${note}.md`,
      title: `Pity rules ${word}`,
      summary: `Hard pity for run ${word} is ninety pulls.`,
      body: `The hard pity is 90 pulls (${word}).`,
    }),
  );
  // Writing to the brain is what the agent is for: no approval.
  await expect(approvalCard(page)).toHaveCount(0);
  await expect(toolCard(page, "Write note").locator(".tool-arg")).toHaveText(`projects/${note}.md`);
  await expect(answers(page).last()).toContainText(`Tool said: saved projects/${note}.md; folder index updated`);

  // The brain is plain files: the note and its line in the folder index are on disk.
  expect(fileText(vaultFile(`projects/${note}.md`))).toContain(`The hard pity is 90 pulls (${word}).`);
  expect(fileText(vaultFile("projects/index.md"))).toContain(`Hard pity for run ${word} is ninety pulls.`);

  await newChat(page);
  await ask(page, toolMessage("read_note", { name: note }));
  await expect(answers(page).last()).toContainText(`The hard pity is 90 pulls (${word}).`);
  await ask(page, toolMessage("search", { query: word }));
  await expect(answers(page).last()).toContainText(note);
  await ask(page, toolMessage("read_index", { path: "projects" }));
  await expect(answers(page).last()).toContainText(`Hard pity for run ${word} is ninety pulls.`);
});

test("a tool call that fails is marked and the reason is shown", async ({ page }) => {
  await open(page);
  await ask(page, toolMessage("read_note", { name: `no-such-note-${unique()}` }));
  const card = toolCard(page, "Read note");
  await expect(card).toHaveClass(/error/);
  await card.getByRole("button").click();
  await expect(card.locator(".tool-pre.output")).not.toBeEmpty();
});
