// Runs one drive script against a verify run in Playwright Firefox. Started by `tv browse`; see ../SKILL.md.
//   node browse.mjs <run.json> <feature> <drive.mjs> [--headed]
// The drive script default-exports async ({ page, ctx }) => {}. ctx gives:
//   ctx.viewer       http://localhost:<port>/ of this run (the admin page; Host must stay "localhost")
//   ctx.run          run.json contents (ports, photos dir, share_port, ...)
//   ctx.step(text)   append a line (local time, like server.log) to evidence/<feature>/steps.log (the action you are about to prove)
//   ctx.shot(name)   evidence/<feature>/<name>.png, viewport screenshot
//   ctx.aria(name)   evidence/<feature>/<name>.aria.yml, ARIA snapshot of <body>
//   ctx.expect(cond, what)  record PASS/FAIL in steps.log; a FAIL makes the process exit 1
//   ctx.until(what, fn, ms) poll fn until it returns something truthy (default 10 s), then record PASS or FAIL
//   ctx.tv(cmd, ...args)    run a tv helper on this run and return its stdout, e.g. ctx.tv("upload", "--name", "A.JPG")
// The drive script is copied to evidence/<feature>/drive.mjs. The browser profile lives in the run's state dir, so localStorage (likes, liked-only) survives between drives of one run.
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const [runJson, feature, script, ...rest] = process.argv.slice(2);
const run = JSON.parse(fs.readFileSync(runJson, "utf8"));
const require = createRequire(path.join(path.dirname(runJson), "..", "node", "package.json"));
const { firefox } = require("playwright");

const out = path.join(run.evidence, feature);
fs.mkdirSync(out, { recursive: true });
if (path.resolve(script) !== path.join(out, "drive.mjs")) fs.copyFileSync(script, path.join(out, "drive.mjs"));
const log = (line) => fs.appendFileSync(path.join(out, "steps.log"), `${new Date().toTimeString().slice(0, 8)} ${line}\n`);
let failed = 0;

const context = await firefox.launchPersistentContext(path.join(run.state, "browser-profile"), {
  headless: !rest.includes("--headed"),
  viewport: { width: 1280, height: 800 },
  acceptDownloads: true,
  downloadsPath: path.join(out, "downloads"),
});
const page = context.pages()[0] ?? (await context.newPage());
page.on("console", (m) => m.type() === "error" && log(`CONSOLE ERROR ${m.text()}`));
page.on("pageerror", (e) => log(`PAGE ERROR ${e.message}`));

const ctx = {
  viewer: run.viewer,
  run,
  out,
  step: (text) => log(`STEP ${text}`),
  shot: async (name) => { await page.screenshot({ path: path.join(out, `${name}.png`) }); log(`SHOT ${name}.png`); },
  aria: async (name) => {
    fs.writeFileSync(path.join(out, `${name}.aria.yml`), await page.locator("body").ariaSnapshot());
    log(`ARIA ${name}.aria.yml`);
  },
  expect: (cond, what) => { log(`${cond ? "PASS" : "FAIL"} ${what}`); if (!cond) failed++; console.log(`${cond ? "PASS" : "FAIL"} ${what}`); },
  until: async (what, fn, ms = 10000) => {
    const end = Date.now() + ms;
    do {
      if (await Promise.resolve().then(fn).catch(() => false)) return ctx.expect(true, what);
      await page.waitForTimeout(100);
    } while (Date.now() < end);
    ctx.expect(false, `${what} (not within ${ms} ms)`);
  },
  tv: (cmd, ...args) => execFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "tv"), [cmd, run.run, ...args], { encoding: "utf8" }),
};

try {
  const drive = (await import(pathToFileURL(path.resolve(script)).href)).default;
  await drive({ page, ctx });
} catch (err) {
  failed++;
  log(`ERROR ${err.stack || err}`);
  console.error(err);
  await page.screenshot({ path: path.join(out, "error.png") }).catch(() => {});
} finally {
  await context.close();
}
console.log(`${failed ? "DRIVE FAILED" : "DRIVE OK"}: evidence in ${out}`);
process.exit(failed ? 1 : 0);
