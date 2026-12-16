import { expect, test } from "@playwright/test";
import {
  accessButton,
  answers,
  approvalCard,
  ask,
  chooseModel,
  closeAccess,
  open,
  openAccess,
  toggleTool,
  toolCard,
  toolMessage,
  unique,
} from "./helpers";

// Models without a search of their own (the scripted model stands for local and OpenAI-compatible ones)
// search through the brain's search service; e2e/stack/server.py stands in for it.

test("a model without its own search searches the web and gets titles, addresses and snippets", async ({ page }) => {
  await open(page);
  const query = `hard pity ${unique()}`;
  await ask(page, toolMessage("web_search", { query }));

  // Searching reads, it changes nothing: no approval.
  await expect(approvalCard(page)).toHaveCount(0);
  const answer = answers(page).last();
  await expect(answer).toContainText(`Tool said: - Result 1 for ${query}`);
  await expect(answer).toContainText("https://example.com/1");
  await expect(answer).toContainText(`Snippet 1 about ${query}.`);
  await expect(answer).toContainText(`Result 3 for ${query}`);

  // The search is listed with the query and what came back.
  const card = toolCard(page, "Search web");
  await expect(card).toHaveClass(/ok/);
  await expect(card.locator(".tool-arg")).toHaveText(query);
  await card.getByRole("button").click();
  await expect(card.locator(".tool-pre.output")).toContainText(`- Result 2 for ${query}\n  https://example.com/2`);
});

test("the model decides how many results it gets", async ({ page }) => {
  await open(page);
  const query = `limited ${unique()}`;
  await ask(page, toolMessage("web_search", { query, limit: 2 }));
  await expect(answers(page).last()).toContainText(`Result 2 for ${query}`);
  await expect(answers(page).last()).not.toContainText(`Result 3 for ${query}`);
});

test("every model of every OpenAI-compatible provider can search", async ({ page }) => {
  await open(page);
  for (const model of ["scripted::scripted-2", "second::second-a"]) {
    await chooseModel(page, model);
    await ask(page, "!context");
    await expect(answers(page).last()).toContainText("web_search");
    const query = `${model.split("::")[1]} ${unique()}`;
    await ask(page, toolMessage("web_search", { query }));
    await expect(answers(page).last()).toContainText(`Result 1 for ${query}`);
  }
});

test("switching Web off takes the search away, switching it on brings it back", async ({ page }) => {
  await open(page);
  const panel = await openAccess(page);
  await toggleTool(panel, "Web", false);
  await expect(accessButton(page)).toHaveText("Ask before changes · brain");
  await closeAccess(page);

  await ask(page, "!context");
  await expect(answers(page).last()).not.toContainText("web_search");
  const query = `switched off ${unique()}`;
  await ask(page, toolMessage("web_search", { query }));
  await expect(answers(page).last()).toContainText("tool 'web_search' is not available to this agent");
  await expect(answers(page).last()).not.toContainText("Result 1");
  await expect(toolCard(page, "Search web")).toHaveClass(/error/);

  await openAccess(page);
  await toggleTool(panel, "Web", true);
  await expect(accessButton(page)).toHaveText("Ask before changes · brain, web");
  await closeAccess(page);
  await ask(page, "!context");
  await expect(answers(page).last()).toContainText("web_search");
  await ask(page, toolMessage("web_search", { query }));
  await expect(answers(page).last()).toContainText(`Result 1 for ${query}`);
  await expect(toolCard(page, "Search web").last()).toHaveClass(/ok/);
});

test("read only still searches the web", async ({ page }) => {
  await open(page);
  const panel = await openAccess(page);
  await panel.getByRole("radio", { name: /^Read only/ }).click();
  await expect(accessButton(page)).toHaveText("Read only · brain, web");
  await closeAccess(page);
  const query = `read only ${unique()}`;
  await ask(page, toolMessage("web_search", { query }));
  await expect(answers(page).last()).toContainText(`Result 1 for ${query}`);
});

test("a search that finds nothing says so", async ({ page }) => {
  await open(page);
  await ask(page, toolMessage("web_search", { query: `nothing-to-find ${unique()}` }));
  await expect(answers(page).last()).toContainText("Tool said: no results");
  await expect(toolCard(page, "Search web")).toHaveClass(/ok/);
});

test("when the search service refuses, the model is told why", async ({ page }) => {
  await open(page);
  await ask(page, toolMessage("web_search", { query: `refuse-json ${unique()}` }));
  await expect(answers(page).last()).toContainText("web search failed: HTTP 403 from SearXNG");
  await expect(answers(page).last()).toContainText("add json to search.formats");
  const card = toolCard(page, "Search web");
  await expect(card).toHaveClass(/error/);

  // An empty query never reaches the service.
  await ask(page, toolMessage("web_search", { query: " " }));
  await expect(answers(page).last()).toContainText("the search query is empty");
});
