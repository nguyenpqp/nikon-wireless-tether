// Feature camera-upload: a photo the camera sends over FTP shows in an open grid without a reload, and in single view; camera status.
// Run: .claude/skills/verify-tether/scripts/tv browse <RUN> camera-upload .claude/skills/verify-tether/drives/camera-upload.mjs
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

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
  const out = ctx.tv("upload", "--name", NAME);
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
  const sent = parseInt(out.match(/^STOR \S+ (\d+)B/m)?.[1], 10);
  const saved = fs.existsSync(onDisk) ? fs.statSync(onDisk).size : 0;
  ctx.expect(saved === sent, `original saved to ${onDisk}: ${saved} B on disk, ${sent} B sent`);
  const api = await page.evaluate(async (n) => (await fetch(`/api/photos?name=${encodeURIComponent(n)}`)).json(), NAME);
  ctx.expect(api.photos?.some((p) => p.name === NAME), `GET /api/photos?name= lists ${NAME}, total=${api.total}`);
  const status = JSON.parse(ctx.tv("api", "GET", "/api/admin/status").split("\n")[1]);
  ctx.expect(status.camera.state === "idle" && status.camera.last_sent, `camera status after the upload: ${status.camera.state}, last_sent=${status.camera.last_sent}`);

  const text = (selector) => page.locator(selector).textContent();
  const [NEXT, LATER] = [NAME.replace(".", "_A."), NAME.replace(".", "_B.")];
  await ctx.until("the bar reads Gửi lần cuối HH:MM", async () => /^Gửi lần cuối \d\d:\d\d/.test(await text("#camera .long")));
  ctx.step("single view at the newest photo: an upload moves the view");
  await page.locator("#mode-single").click();
  await page.keyboard.press("End");
  ctx.tv("upload", "--name", NEXT);
  await ctx.until(`#filename follows to ${NEXT}`, async () => (await text("#filename")) === NEXT);
  ctx.step("on an older photo (ArrowRight): an upload only offers the new photo");
  await page.keyboard.press("ArrowRight");
  await ctx.until("ArrowRight shows the photo before it", async () => (await text("#filename")) === NAME);
  ctx.tv("upload", "--name", LATER);
  const live = page.getByRole("button", { name: "Có ảnh mới, bấm để xem" });
  await live.waitFor();
  ctx.expect((await text("#filename")) === NAME, "the view stays on the older photo");
  await live.click();
  await ctx.until(`Có ảnh mới, bấm để xem opens ${LATER}`, async () => (await text("#filename")) === LATER);

  ctx.step("Cài máy ảnh, then a login with a wrong password");
  await page.locator("#admin-open").click();
  await page.locator("#setup-open").click();
  await ctx.until("#camera-text says the camera logged out", async () => (await text("#camera-text")).startsWith("Máy ảnh đã ngắt kết nối. Lần đăng nhập cuối từ 127.0.0.1"));
  await ctx.until(`#camera-photo names ${LATER}`, async () => (await text("#camera-photo")).includes(LATER));
  const login = spawnSync("curl", ["-s", "--user", `${ctx.run.user}:wrong`, `ftp://127.0.0.1:${ctx.run.ftp_port}/`]);
  ctx.expect(login.status === 67, `curl exit ${login.status} (67 = login denied)`);
  await ctx.until("#camera-status is login_failed and names Password", async () =>
    (await page.locator("#camera-status").getAttribute("data-state")) === "login_failed" && (await text("#camera-text")).includes("Password"));
  await ctx.shot("3-login-failed");
};
