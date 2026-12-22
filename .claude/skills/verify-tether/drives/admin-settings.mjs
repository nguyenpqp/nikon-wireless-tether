// Feature admin-settings: camera steps, FTP settings, an invalid port and user, changing the folder, cache size, limits, clearing, and opening.
// Leaves the run with FTP user verify2 and another receive folder, so doctor reports the folder afterwards.
import { spawnSync } from "node:child_process";
import fs from "node:fs";

export default async ({ page, ctx }) => {
  const { run } = ctx;
  const text = async (selector) => (await page.locator(selector).textContent()).trim();
  const config = () => JSON.parse(fs.readFileSync(`${run.state}/config.json`, "utf8"));
  const login = (user) => spawnSync("curl", ["-s", "--user", `${user}:${run.password}`, `ftp://127.0.0.1:${run.ftp_port}/`]).status;
  const menu = async (item) => { await page.locator("#admin-open").click(); await page.locator(item).click(); };
  const count = (kind) => text(`#cache-box .cache-kind[data-kind="${kind}"] .cache-count`);

  await page.goto(ctx.viewer);
  await page.locator("#mode-grid").click();
  await page.locator("#grid button.thumb[title]").first().waitFor();
  await menu("#setup-open");
  for (const mode of ["#mode-ap", "#mode-hotspot", "#mode-router"]) {
    await page.locator(mode).click();
    ctx.expect((await page.locator(mode).getAttribute("aria-pressed")) === "true", `${mode} is pressed: ${await text(mode)}`);
  }
  ctx.expect((await text("#v-port")) === String(run.ftp_port) && (await text("#v-user")) === run.user, "the steps show this run's port and user");
  await ctx.shot("1-setup");

  ctx.step("save user verify2");
  await page.locator("details#edit > summary").click();
  await page.locator("#f-user").fill("verify2");
  await page.locator("#settings-save").click();
  await ctx.until("#settings-note says Đã áp dụng", async () => (await text("#settings-note")).startsWith("Đã áp dụng."));
  ctx.expect(config().user === "verify2", "config.json has verify2");
  ctx.expect(login("verify2") === 0, "FTP accepts verify2");
  ctx.expect(login(run.user) === 67, "FTP refuses the old user");

  ctx.step("a clashing port and user anonymous are refused");
  const before = JSON.stringify(config());
  await page.locator("#f-ftp-port").fill(String(run.share_port));
  await page.locator("#settings-save").click();
  await ctx.until("the FTP port field says it clashes", async () => (await text('[data-for="ftp.port"]')).startsWith("Trùng với một cổng khác"));
  ctx.expect((await text("#settings-note")) === "Chưa lưu. Sửa các ô báo lỗi.", "#settings-note says nothing was saved");
  await page.locator("#f-ftp-port").fill(String(run.ftp_port));
  await page.locator("#f-user").fill("anonymous");
  await page.locator("#settings-save").click();
  await ctx.until("the User field refuses anonymous", async () => (await text('[data-for="ftp.user"]')).includes("anonymous"));
  ctx.expect(JSON.stringify(config()) === before, "config.json is unchanged");
  await ctx.shot("2-refused");
  await ctx.aria("2-refused");
  ctx.step("closing with an unsaved change asks first");
  await page.locator("#setup-close").click();
  await page.locator("#confirm-ok").click();
  await page.locator("#setup").waitFor({ state: "hidden" });

  ctx.step("Đổi thư mục");
  const other = `${run.state}/other`;
  fs.mkdirSync(other);
  fs.copyFileSync(`${run.photos}/SEED_0001.JPG`, `${other}/OTHER_0001.JPG`);
  ctx.tv("pick-folder", other);
  await menu("#setup-open");
  await page.locator("#change-folder").click();
  await ctx.until("the page shows the other folder", async () => (await page.locator('#grid button.thumb[title="OTHER_0001.JPG"]').count()) === 1);
  ctx.expect(config().last_dir === other, "config.json has last_dir");
  await page.locator("#setup-close").click();

  ctx.step("Cài đặt khác: size, limits, clear, open");
  await menu("#other-open");
  await ctx.until("the thumbnail cache is not empty", async () => parseInt(await count("thumbs"), 10) > 0);
  ctx.step(await text("#cache-box"));
  await page.locator("#f-thumb-cache").fill("31");
  await page.locator("#other-save").click();
  await ctx.until("31 MB is refused", async () => (await text('[data-for="thumb_cache_mb"]')) !== "");
  await page.locator("#f-thumb-cache").fill("100");
  await page.locator("#f-preview-cache").fill("200");
  await page.locator("#other-save").click();
  await ctx.until("#other-note says Đã lưu.", async () => (await text("#other-note")) === "Đã lưu.");
  ctx.expect(config().thumb_cache_mb === 100 && config().preview_cache_mb === 200, "config.json has both limits");
  await page.locator("#cache-clear").click();
  await ctx.until("both caches read 0 ảnh", async () => (await count("thumbs")) === "0 ảnh" && (await count("previews")) === "0 ảnh");
  ctx.expect((await text("#cache-note")).startsWith("Đã xóa."), `#cache-note: ${await text("#cache-note")}`);
  await ctx.shot("3-cleared");
  await page.locator("#cache-open").click();
  await ctx.until("opened.log names the cache folder", () => fs.readFileSync(`${run.evidence}/opened.log`, "utf8").includes(`${run.state}/cache`));
  await page.reload();
  await ctx.until("the thumbnail is made again", async () => page.locator("#grid button.thumb img").first().evaluate((img) => img.complete && img.naturalWidth > 0));

  const refused = await page.request.get(ctx.viewer, { headers: { "X-Forwarded-For": "203.0.113.5" } });
  ctx.expect(refused.status() === 403, "a forwarded request to the admin page gets 403");
};
