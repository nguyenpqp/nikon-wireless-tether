// Feature folder-sync: JPEGs copied into or deleted from the folder by hand, a folder that goes missing, and Thử lại.
// Takes about 75 s: a photo with bytes after its end is listed only after a minute unchanged.
import fs from "node:fs";

export default async ({ page, ctx }) => {
  const dir = ctx.run.photos;
  const text = (selector) => page.locator(selector).textContent();
  const tile = (name) => page.locator(`#grid button.thumb[title="${name}"]`);
  const count = (want) => ctx.until(`#count reads "${want}"`, async () => (await text("#count")) === want);
  const api = (path) => JSON.parse(ctx.tv("api", "GET", path).split("\n")[1]);

  await page.goto(ctx.viewer);
  await page.locator("#mode-grid").click();
  await count("3 ảnh");
  await ctx.shot("1-before");
  const whole = fs.readFileSync(`${dir}/SEED_0001.JPG`);

  ctx.step("copy HAND_0001.JPG in, delete SEED_0002.JPG");
  fs.writeFileSync(`${dir}/HAND_0001.JPG`, whole);
  await tile("HAND_0001.JPG").waitFor({ timeout: 5000 });
  await count("4 ảnh");
  fs.unlinkSync(`${dir}/SEED_0002.JPG`);
  await ctx.until("the tile of SEED_0002.JPG is gone", async () => (await tile("SEED_0002.JPG").count()) === 0);
  await count("3 ảnh");

  ctx.step("copy in a text file, a cut photo, and a photo with bytes after its end");
  const started = Date.now();
  fs.writeFileSync(`${dir}/notes.txt`, "notes");
  fs.writeFileSync(`${dir}/CUT.JPG`, whole.subarray(0, whole.length >> 1));
  fs.writeFileSync(`${dir}/TRAIL.JPG`, Buffer.concat([whole, Buffer.from("bytes after the picture")]));
  await tile("TRAIL.JPG").waitFor({ timeout: 90000 });
  const seconds = Math.round((Date.now() - started) / 1000);
  ctx.expect(seconds >= 55, `TRAIL.JPG was listed after ${seconds} s, once it had been still for a minute`);
  await count("4 ảnh");
  ctx.expect((await tile("CUT.JPG").count()) === 0, "the cut photo is not listed");
  fs.unlinkSync(`${dir}/CUT.JPG`);  // Thử lại lists any photo older than a minute, a cut one too
  await ctx.shot("2-after-copies");

  ctx.step("the folder goes missing");
  fs.renameSync(dir, `${dir}.away`);
  await page.locator(".folder-missing #admin-open").waitFor();
  ctx.expect((await text("#empty")).includes("Thư mục không còn"), `#empty: ${(await text("#empty")).trim()}`);
  ctx.expect(api("/api/folder").missing === true, "/api/folder says missing");
  await page.locator("#admin-open").click();
  await page.locator("#setup-open").click();
  await page.locator("#retry-folder").waitFor();
  ctx.expect((await text("#camera-text")).startsWith("Không thấy thư mục nhận ảnh"), `#camera-text: ${await text("#camera-text")}`);
  ctx.expect((await text("#change-folder")).trim() === "Chọn thư mục khác", "the change button reads Chọn thư mục khác");
  await ctx.shot("3-missing");
  await ctx.aria("3-missing");

  ctx.step("the folder is back: Thử lại");
  fs.renameSync(`${dir}.away`, dir);
  await page.locator("#retry-folder").click();
  await count("4 ảnh");
  await ctx.until("the red dot is gone", async () => (await page.locator(".folder-missing").count()) === 0);
  ctx.expect(api("/api/admin/status").camera.state === "none", "FTP is back, camera.state is none");
  await ctx.shot("4-retried");
  await ctx.aria("4-retried");
};
