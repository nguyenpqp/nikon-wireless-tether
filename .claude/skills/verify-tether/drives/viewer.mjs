// Feature viewer: open from the grid, step, info, zoom, close; download from an album page, since localhost hides the link.
import { createHash } from "node:crypto";
import fs from "node:fs";

export default async ({ page, ctx }) => {
  const text = (selector) => page.locator(selector).textContent();
  const shows = (name) => ctx.until(`#filename reads ${name}`, async () => (await text("#filename")) === name);
  const transform = () => page.locator("#photo").evaluate((img) => getComputedStyle(img).transform);
  const pressed = (id) => page.locator(id).getAttribute("aria-pressed");

  await page.goto(ctx.viewer);
  ctx.expect((await pressed("#mode-single")) === "true", "the page on this computer starts in single view");
  await page.keyboard.press("g");
  await ctx.until("g switches to the grid", async () => (await pressed("#mode-grid")) === "true");
  await ctx.shot("1-grid");
  ctx.step("open SEED_0002.JPG from its tile");
  await page.locator('#grid button.thumb[title="SEED_0002.JPG"]').click();
  await shows("SEED_0002.JPG");
  ctx.expect((await pressed("#mode-grid")) === "true", "Lưới ảnh stays pressed for a photo opened from the grid");
  await page.keyboard.press("ArrowLeft");
  await shows("SEED_0003.JPG");
  await page.keyboard.press("ArrowRight");
  await shows("SEED_0002.JPG");
  await page.keyboard.press("ArrowRight");
  await shows("SEED_0001.JPG");
  await page.keyboard.press("End");
  await shows("SEED_0003.JPG");

  ctx.step("i opens the info");
  await page.keyboard.press("i");
  await page.locator("#details").waitFor();
  await ctx.until("#exposure has 1/250, f/2.8, ISO 400 and 50mm", async () => {
    const line = await text("#exposure");
    return ["1/250", "f/2.8", "ISO 400", "50mm"].every((part) => line.includes(part));
  });
  ctx.expect((await text("#meta")).includes("NIKON Z5_2"), "#meta names the camera");
  await ctx.shot("2-info");
  await ctx.aria("2-info");
  await page.keyboard.press("i");
  await page.locator("#details").waitFor({ state: "hidden" });

  ctx.step("1 shows 100%, 0 fits again, a double-click zooms");
  const fitted = await transform();
  await page.keyboard.press("1");
  await ctx.until("#note reads 100%", async () => (await text("#note")).includes("100%"));
  await ctx.until("the photo is larger on screen", async () => (await transform()) !== fitted);
  await ctx.shot("3-zoomed");
  await page.keyboard.press("0");
  await ctx.until("0 brings the fitted transform back", async () => (await transform()) === fitted);
  await page.mouse.dblclick(640, 400);
  await ctx.until("a double-click zooms", async () => (await transform()) !== fitted);
  await page.keyboard.press("0");
  await ctx.until("fitted again", async () => (await transform()) === fitted);
  await page.keyboard.press("+");
  await ctx.until("+ zooms in", async () => (await transform()) !== fitted);
  await page.keyboard.press("-");
  await ctx.until("- zooms back out", async () => (await transform()) === fitted);
  await page.keyboard.press("Escape");
  await page.locator('#grid button.thumb.sel[title="SEED_0003.JPG"]').waitFor();
  ctx.expect(await page.locator("#grid").isVisible(), "Escape returns to the grid, with the open photo selected");

  await page.locator('#grid button.thumb[title="SEED_0001.JPG"]').click();
  await shows("SEED_0001.JPG");
  await page.locator("#close").click();
  await page.locator('#grid button.thumb.sel[title="SEED_0001.JPG"]').waitFor();
  ctx.expect(!(await page.locator("#close").isVisible()), "Đóng, về lưới ảnh returns to the grid");

  ctx.step("download on the receive folder's album page");
  ctx.expect(!(await page.locator("#download").isVisible()), "localhost offers no download");
  await page.locator("#admin-open").click();
  await page.locator("#share-open").click();
  await page.locator("#share-toggle").click();
  const link = page.locator(".album-link").filter({ hasText: "Trong nhà" }).locator("a").first();
  await link.waitFor();
  const album = await page.context().newPage();
  await album.goto(await link.getAttribute("href"));
  await album.locator('#grid button.thumb[title="SEED_0003.JPG"]').click();
  const arriving = album.waitForEvent("download");
  await album.locator("#download").click();
  const file = `${ctx.out}/SEED_0003.JPG`;
  await (await arriving).saveAs(file);
  const sha = (name) => createHash("sha256").update(fs.readFileSync(name)).digest("hex");
  ctx.expect(sha(file) === sha(`${ctx.run.photos}/SEED_0003.JPG`), "the download is the original, byte for byte");
  await ctx.until("the tile is marked .got", async () => (await album.locator('#grid button.thumb.got[title="SEED_0003.JPG"]').count()) === 1);
  await album.screenshot({ path: `${ctx.out}/4-album-downloaded.png` });
  await album.close();
};
