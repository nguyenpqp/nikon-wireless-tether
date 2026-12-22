// Feature album-sharing: sharing on and off, a second album, the family link, pause, rename, new link, missing folder, port, remove.
import fs from "node:fs";
import net from "node:net";

export default async ({ page, ctx }) => {
  const text = (selector) => page.locator(selector).textContent();
  const share = () => JSON.parse(ctx.tv("api", "GET", "/api/admin/share").split("\n")[1]);
  const heading = (p, want) => ctx.until(`the visitor sees "${want}"`, async () => (await p.locator("h1").first().textContent()).trim() === want, 20000);
  const status = async (url) => (await page.request.get(url)).status();
  const accept = (start) => page.once("dialog", async (d) => {
    ctx.expect(d.message().startsWith(start), `native confirm: ${d.message()}`);
    await d.accept();
  });
  const fam = `${ctx.run.state}/fam`;
  fs.mkdirSync(fam);
  for (const n of [1, 2, 3]) fs.copyFileSync(`${ctx.run.photos}/SEED_000${n}.JPG`, `${fam}/SEED_000${n}.JPG`);
  const row = page.locator(".album").filter({ has: page.locator(".album-path", { hasText: "/fam" }) });
  const own = page.locator(".album").filter({ has: page.locator(".album-badge") });
  const href = (album) => album.locator(".album-link").filter({ hasText: "Trong nhà" }).locator("a").first().getAttribute("href");

  await page.goto(ctx.viewer);
  await page.locator("#admin-open").click();
  await page.locator("#share-open").click();
  ctx.expect((await own.count()) === 1 && (await own.locator(".album-badge").textContent()).trim() === "Thư mục nhận ảnh", "the receive folder already is an album, with its badge");
  await ctx.shot("1-before");
  ctx.step("Bật chia sẻ, then Thêm album…");
  await page.locator("#share-toggle").click();
  await ctx.until("the button reads Tắt chia sẻ", async () => (await text("#share-toggle")).trim() === "Tắt chia sẻ");
  const on = share();
  ctx.expect(on.on && on.listening && on.port === ctx.run.share_port, `/api/admin/share: on=${on.on} listening=${on.listening} port=${on.port}`);
  ctx.expect(fs.readFileSync(`${ctx.run.state}/tailscale.json`, "utf8").includes("--bg"), "the fake tailscale got the funnel call");
  ctx.tv("pick-folder", fam);
  await page.locator("#album-add").click();
  await row.waitFor();
  await ctx.until("the row shows /fam · 3 ảnh", async () => (await row.locator(".album-path").textContent()).includes("/fam · 3 ảnh"));
  await ctx.shot("2-two-albums");
  await ctx.aria("2-two-albums");

  ctx.expect((await own.getByRole("button", { name: "Xóa album" }).count()) === 0, "the receive folder's album has no Xóa album");
  ctx.tv("pick-folder", ctx.run.photos);
  await page.locator("#album-add").click();
  await ctx.until("adding the receive folder again is refused", async () => (await text("#album-note")).includes("Thư mục này đã là một album."));
  ctx.expect((await page.locator(".album").count()) === 2, "there are still two albums");

  ctx.step("family opens both links; the camera sends a photo");
  const visitor = await page.context().newPage();
  const first = await href(row);
  await visitor.goto(first);
  await ctx.until("the album page shows 3 tiles", async () => (await visitor.locator("#grid button.thumb[title]").count()) === 3);
  ctx.expect(!(await visitor.locator("#admin-open").isVisible()), "no Quản trị on an album page");
  ctx.expect(await visitor.evaluate(async () => (await (await fetch("api/folder")).json()).album === true), "api/folder says album: true");
  const live = await page.context().newPage();
  await live.goto(await href(own));
  await live.locator("#grid button.thumb[title]").first().waitFor();
  ctx.tv("upload", "--name", "ALBUM_LIVE.JPG");
  await live.locator('#grid button.thumb[title="ALBUM_LIVE.JPG"]').waitFor({ timeout: 10000 });
  ctx.expect(true, "the upload appears on the open album page");
  await live.close();

  ctx.step("pause and restore");
  await page.getByRole("button", { name: 'Tắt album "fam"' }).click();
  await heading(visitor, "Album đang tạm tắt");
  await visitor.screenshot({ path: `${ctx.out}/3-paused.png` });
  await page.getByRole("button", { name: 'Bật album "fam"' }).click();
  await visitor.locator("#grid button.thumb[title]").first().waitFor({ timeout: 20000 });
  ctx.expect(visitor.url() === first, "the same link shows photos again without a reload by hand");

  ctx.step("rename, then a new link");
  await row.locator("input.album-name").fill("Gia đình");
  await page.keyboard.press("Tab");
  await ctx.until("the open album page takes the new name", async () => (await visitor.locator("#folder-name").textContent()).trim() === "Gia đình");
  accept("Đổi link của album");
  await row.getByRole("button", { name: "Đổi link" }).click();
  await ctx.until("the row shows another link", async () => (await href(row)) !== first);
  await heading(visitor, "Link này không dùng được nữa");
  ctx.expect((await status(first)) === 403, "the old link answers 403");
  const second = await href(row);
  ctx.expect((await status(second)) === 200, "the new link answers 200");
  await visitor.close();

  ctx.step("the album's folder goes missing and comes back");
  fs.renameSync(fam, `${fam}.away`);
  await page.locator(".album.missing").waitFor({ timeout: 20000 });
  ctx.expect((await page.locator(".albums-missing #admin-open").count()) === 1, "the gear has its red dot");
  await ctx.shot("4-missing");
  fs.renameSync(`${fam}.away`, fam);
  await row.getByRole("button", { name: "Thử lại" }).click();
  await ctx.until("Thử lại brings the album back", async () => (await page.locator(".album.missing").count()) === 0);

  ctx.step("Đổi cổng");
  const port = await new Promise((ok) => { const s = net.createServer().listen(0, "0.0.0.0", () => { const p = s.address().port; s.close(() => ok(p)); }); });
  await page.locator("#f-share-port").fill(String(port));
  await page.locator("#share-port-save").click();
  await ctx.until("the link has the new port", async () => new URL(await href(row)).port === String(port));
  ctx.expect(share().port === port && (await status(await href(row))) === 200, "the album answers on the new port");

  ctx.step("remove the album, then Tắt chia sẻ");
  const last = await href(row);
  accept("Xóa album");
  await row.getByRole("button", { name: "Xóa album" }).click();
  await ctx.until("the row is gone", async () => (await row.count()) === 0);
  ctx.expect((await status(last)) === 403, "its link answers 403");
  ctx.expect(fs.readdirSync(fam).length === 3, "its photos are untouched");
  await page.locator("#share-toggle").click();
  await ctx.until("sharing is off", async () => (await text("#share-text")).includes("Đang tắt"));
  ctx.expect(await page.request.get(last, { timeout: 3000 }).then(() => false, () => true), "the album port is closed");
  await ctx.shot("5-off");
};
