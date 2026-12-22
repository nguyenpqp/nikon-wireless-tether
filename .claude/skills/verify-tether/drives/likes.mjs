// Feature likes: like from the photo and from a tile, filter, reload, a deleted liked photo, and separate likes on an album page.
import fs from "node:fs";

export default async ({ page, ctx }) => {
  const text = (selector) => page.locator(selector).textContent();
  const tile = (name) => page.locator(`#grid button.thumb[title="${name}"]`);
  const liked = (name) => ctx.until(`${name} has .liked`, async () => /\bliked\b/.test(await tile(name).getAttribute("class")));
  const count = (want) => ctx.until(`#count reads "${want}"`, async () => (await text("#count")) === want);
  const stored = async (p, id) => JSON.parse((await p.evaluate((key) => localStorage.getItem(key), `likes:${id}`)) ?? "[]").sort().join();

  await page.goto(ctx.viewer);
  await page.locator("#mode-grid").click();
  await count("3 ảnh");
  ctx.expect(!(await page.locator("#liked-only").isVisible()), "no filter button while nothing is liked");

  ctx.step("like SEED_0003.JPG in the photo view, SEED_0001.JPG on its tile");
  await tile("SEED_0003.JPG").click();
  await page.locator("#like").click();
  await ctx.until("#like is pressed and now named Bỏ thích", async () =>
    (await page.locator("#like").getAttribute("aria-pressed")) === "true" && (await page.getByRole("button", { name: "Bỏ thích" }).count()) === 1);
  await page.keyboard.press("Escape");
  await liked("SEED_0003.JPG");
  await tile("SEED_0001.JPG").hover();
  await tile("SEED_0001.JPG").locator(".thumb-heart").click();
  await liked("SEED_0001.JPG");
  ctx.expect(await tile("SEED_0001.JPG").isVisible(), "the tile heart opened no photo");
  await ctx.shot("1-liked");

  ctx.step("filter, then reload");
  await page.getByRole("button", { name: "Chỉ xem ảnh đã thích" }).click();
  await count("2 ảnh đã thích");
  await ctx.until("2 tiles are left", async () => (await page.locator("#grid button.thumb[title]").count()) === 2);
  await page.reload();
  await count("2 ảnh đã thích");
  await liked("SEED_0001.JPG");
  const id = await page.evaluate(async () => (await (await fetch("api/folder")).json()).id);
  ctx.expect((await stored(page, id)) === "SEED_0001.JPG,SEED_0003.JPG", `localStorage likes:${id} holds both names`);
  await ctx.shot("2-filtered");
  await ctx.aria("2-filtered");

  ctx.step("the album page of the same folder keeps its own likes");
  await page.locator("#admin-open").click();
  await page.locator("#share-open").click();
  await page.locator("#share-toggle").click();
  const link = page.locator(".album-link").filter({ hasText: "Trong nhà" }).locator("a").first();
  await link.waitFor();
  const album = await page.context().newPage();
  await album.goto(await link.getAttribute("href"));
  const other = album.locator('#grid button.thumb[title="SEED_0002.JPG"]');
  await other.hover();
  ctx.expect((await album.locator("#grid button.thumb.liked").count()) === 0, "the album page starts without likes");
  await other.locator(".thumb-heart").click();
  const albumId = await album.evaluate(async () => (await (await fetch("api/folder")).json()).id);
  await ctx.until(`the album page stores likes:${albumId}`, async () => (await stored(album, albumId)) === "SEED_0002.JPG");
  ctx.expect(albumId !== id, "the album and the folder have different ids");
  await album.close();
  await page.locator("#share-close").click();
  ctx.expect((await stored(page, id)) === "SEED_0001.JPG,SEED_0003.JPG", "the admin page's likes are unchanged");

  ctx.step("delete a liked photo, then unlike the last one");
  fs.unlinkSync(`${ctx.run.photos}/SEED_0001.JPG`);
  await count("1 ảnh đã thích");
  await tile("SEED_0003.JPG").hover();
  await tile("SEED_0003.JPG").locator(".thumb-heart").click();
  await count("0 ảnh đã thích");
  ctx.expect(await page.locator("#no-likes").isVisible(), `#no-likes: ${(await text("#no-likes")).trim()}`);
  await ctx.shot("3-no-likes");
  await page.locator("#liked-only").click();
  await count("2 ảnh");
  ctx.expect(!(await page.locator("#liked-only").isVisible()), "the filter button is hidden again");
};
