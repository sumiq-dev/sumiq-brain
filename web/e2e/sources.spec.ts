import { expect, test } from "@playwright/test";
import { answers, ask, expectNoViolations, open, toolMessage, unique } from "./helpers";

// Under an answer that used the web: the pages it drew on, as links (see lib/sources.ts for the rule).

const sources = (page: import("@playwright/test").Page) => page.getByRole("navigation", { name: "Sources" });

test("an answer from a web search lists its sources as links", async ({ page }) => {
  await open(page);
  const query = `sources ${unique()}`;
  await ask(page, toolMessage("web_search", { query }));

  await expect(sources(page)).toHaveCount(1);
  // The row belongs to the answer, not to the tool card.
  await expect(answers(page).last().getByRole("navigation", { name: "Sources" })).toBeVisible();
  const links = sources(page).getByRole("link");
  await expect(links).toHaveCount(3);
  await expect(links.first()).toContainText("example.com");
  await expect(links.first()).toContainText(`Result 1 for ${query}`);
  await expect(links.first()).toHaveAttribute("href", "https://example.com/1");
  await expect(links.first()).toHaveAttribute("target", "_blank");
  await expect(links.first()).toHaveAttribute("rel", /noopener/);
  await expectNoViolations(page);
});

test("sources are kept with the conversation", async ({ page }) => {
  await open(page);
  await ask(page, toolMessage("web_search", { query: `kept ${unique()}` }));
  await expect(sources(page).getByRole("link")).toHaveCount(3);
  await page.reload();
  await expect(sources(page).getByRole("link")).toHaveCount(3);
});

test("each answer has its own sources, and answers without the web have none", async ({ page }) => {
  await open(page);
  await ask(page, "no web needed");
  await expect(sources(page)).toHaveCount(0);

  const first = `first ${unique()}`;
  await ask(page, toolMessage("web_search", { query: first, limit: 1 }));
  await ask(page, toolMessage("read_index", { path: "." }));
  const second = `second ${unique()}`;
  await ask(page, toolMessage("web_search", { query: second, limit: 2 }));

  await expect(sources(page)).toHaveCount(2);
  await expect(sources(page).first().getByRole("link")).toHaveText([new RegExp(`Result 1 for ${first}`)]);
  await expect(sources(page).last().getByRole("link")).toHaveCount(2);
  await expect(sources(page).last()).toContainText(`Result 2 for ${second}`);
});

test("a search that failed or found nothing leaves no sources", async ({ page }) => {
  await open(page);
  await ask(page, toolMessage("web_search", { query: `nothing-to-find ${unique()}` }));
  await ask(page, toolMessage("web_search", { query: `refuse-json ${unique()}` }));
  await expect(sources(page)).toHaveCount(0);
});
