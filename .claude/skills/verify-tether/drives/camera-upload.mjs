// Feature camera-upload: a photo the camera sends over FTP shows in an open grid without a reload.
// Run: .claude/skills/verify-tether/scripts/tv browse <RUN> camera-upload .claude/skills/verify-tether/drives/camera-upload.mjs
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const TV = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "scripts", "tv");
const NAME = `VERIFY_${Date.now() % 10000}.JPG`;

export default async ({ page, ctx }) => {
  ctx.step(`open the admin viewer ${ctx.viewer}`);
  await page.goto(ctx.viewer);
  ctx.step("choose the grid view (button 'Lưới ảnh'); the page may open on a single photo with the side strip");
  await page.getByRole("button", { name: "Lưới ảnh" }).click();
  await page.locator("#grid button.thumb[title]").first().waitFor();
  // The grid is virtualized: only tiles near the viewport exist, so the total comes from #count, not the DOM.
  const countBefore = await page.locator("#count").textContent();
  const before = parseInt(countBefore, 10);
  ctx.expect(before > 0, `grid shows the seeded photos, #count="${countBefore}"`);
  await ctx.shot("1-before");

  ctx.step(`camera sends ${NAME} over FTP (tv upload, PASV, STOR)`);
  const out = execFileSync(TV, ["upload", ctx.run.run, "--name", NAME], { encoding: "utf8" });
  ctx.step(out.trim());

  const tile = page.locator(`#grid button.thumb[title="${NAME}"]`);
  await tile.waitFor({ timeout: 10000 });
  ctx.expect(true, `tile ${NAME} appeared in the open grid without a reload`);
  await page.locator("#count").filter({ hasText: `${before + 1} ảnh` }).waitFor({ timeout: 5000 });
  ctx.expect(true, `#count reads "${await page.locator("#count").textContent()}"`);
  const thumbLoaded = await tile.locator("img").evaluate((img) => img.complete && img.naturalWidth > 0);
  ctx.expect(thumbLoaded, "the new tile's thumbnail image decoded");
  await ctx.shot("2-after-upload");
  await ctx.aria("2-after-upload");

  const folder = await page.evaluate(async () => (await (await fetch("/api/folder")).json()).path);  // may differ from run.photos after Đổi thư mục
  const onDisk = path.join(folder, NAME);
  ctx.expect(fs.existsSync(onDisk), `original saved to ${onDisk} (${fs.existsSync(onDisk) ? fs.statSync(onDisk).size : 0} B)`);
  const api = await page.evaluate(async (n) => (await fetch(`/api/photos?name=${encodeURIComponent(n)}`)).json(), NAME);
  ctx.expect(api.photos?.some((p) => p.name === NAME), `GET /api/photos?name= lists ${NAME}, total=${api.total}`);
  const status = JSON.parse(execFileSync(TV, ["api", ctx.run.run, "GET", "/api/admin/status"], { encoding: "utf8" }).split("\n")[1]);
  ctx.expect(["idle", "connected"].includes(status.camera.state), `camera status after the upload: ${status.camera.state}, last_sent=${status.camera.last_sent}`);
};
