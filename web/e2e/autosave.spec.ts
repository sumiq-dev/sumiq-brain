import { expect, test, type Page } from "@playwright/test";
import { ask, chooseRecipe, expectNoViolations, newChat, open, sidebarThread, unique, userMessages } from "./helpers";

// Saving without the button. The test stack offers to save a conversation of two messages or more when
// it is left (conversations.save: ask, min_turns: 2); the Keeper recipe saves it (save: always).

const offer = (page: Page) => page.locator(".save-offer");
const savedState = (page: Page) => page.locator(".saved-state");
const openThread = (page: Page, title: string) => sidebarThread(page, title).locator(".thread-title").click();

test("leaving a conversation offers to save it; Save puts it into the brain", async ({ page }) => {
  await open(page);
  const word = unique();
  await ask(page, `short one ${word}`);
  await newChat(page);
  await expect(offer(page)).toHaveCount(0); // one message is not worth asking about

  await ask(page, `worth keeping ${word}`);
  await ask(page, "and a second message");
  await newChat(page);
  await expect(offer(page)).toHaveText(new RegExp(`Save “worth keeping ${word}” into the brain\\?`));
  await expectNoViolations(page);
  await offer(page).getByRole("button", { name: "Save", exact: true }).click();
  await expect(offer(page)).toContainText("is being saved into the brain.");
  await expect(sidebarThread(page, `worth keeping ${word}`)).toContainText("in the brain");

  await openThread(page, `worth keeping ${word}`);
  await expect(offer(page)).toHaveCount(0); // back in it, the top bar says where it is
  await expect(savedState(page)).toHaveText("In the brain · 1 note", { timeout: 15_000 });

  // Everything is in the brain: leaving again asks nothing. After another message it asks about that.
  await newChat(page);
  await expect(page.locator(".topbar .title")).toHaveText("New chat");
  await expect(offer(page)).toHaveCount(0);
  await openThread(page, `worth keeping ${word}`);
  await expect(userMessages(page)).toHaveCount(2); // loaded, before the next message goes out
  await ask(page, "a third message");
  await newChat(page);
  await expect(offer(page)).toContainText("has new messages that aren't in the brain yet. Save them?");
});

test("Not now leaves the conversation out of the brain and doesn't ask again", async ({ page }) => {
  await open(page);
  const word = unique();
  await ask(page, `not this one ${word}`);
  await ask(page, "second message");
  await newChat(page);
  await offer(page).getByRole("button", { name: "Not now" }).click();
  await expect(offer(page)).toHaveCount(0);

  await openThread(page, `not this one ${word}`);
  await expect(page.getByRole("button", { name: "Save to brain", exact: true })).toBeVisible(); // still possible
  await newChat(page);
  await expect(page.locator(".topbar .title")).toHaveText("New chat");
  await expect(offer(page)).toHaveCount(0);
  await expect(sidebarThread(page, `not this one ${word}`)).not.toContainText("in the brain");
});

test("a recipe that always saves does so when its conversation is left", async ({ page }) => {
  await open(page);
  await chooseRecipe(page, "keeper");
  const word = unique();
  await ask(page, `kept ${word}`);
  await ask(page, "second message");
  await newChat(page);
  await expect(offer(page)).toHaveText(new RegExp(`“kept ${word}” is being saved into the brain\\.`));
  await expect(offer(page).getByRole("button", { name: "Save", exact: true })).toHaveCount(0);
  await expect(sidebarThread(page, `kept ${word}`)).toContainText("in the brain");
  await openThread(page, `kept ${word}`);
  await expect(savedState(page)).toHaveText("In the brain · 1 note", { timeout: 15_000 });
});
