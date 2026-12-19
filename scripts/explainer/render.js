// Captured at 2x (1920x1080) so text stays sharp; no dither, since flat UI colours fit in 256.
// Render explainer.html to site/img/vaundro-explainer.gif (needs Playwright with Chromium, and ffmpeg).
//   node scripts/explainer/render.js [fps=20] [width=1920] [only=t1,t2,...  (stills to a folder, for checking)]
const { chromium } = require("playwright");
const { execFileSync } = require("child_process");
const fs = require("fs"), os = require("os"), path = require("path"), url = require("url");

const arg = (k, d) => (process.argv.find((a) => a.startsWith(k + "=")) || "=" + d).split("=")[1];
const fps = +arg("fps", 20), width = +arg("width", 1920), only = arg("only", "");
const out = path.join(__dirname, "../../site/img/vaundro-explainer.gif");

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "explainer-"));
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 960, height: 540 }, deviceScaleFactor: 2 });
  await page.goto(url.pathToFileURL(path.join(__dirname, "explainer.html")).href + "?still");
  await page.waitForFunction("window.ready === true");
  const len = await page.evaluate("LEN");
  const times = only ? only.split(",").map(Number) : [];
  if (!only) for (let t = 0; t < len; t += 1000 / fps) times.push(Math.round(t));
  const stage = page.locator("#s");
  for (const [i, t] of times.entries()) {
    await page.evaluate(`render(${t})`);
    await stage.screenshot({ path: path.join(tmp, (only ? String(t) : "") + String(i).padStart(4, "0") + ".png") });
  }
  await browser.close();
  if (only) return console.log(tmp);
  execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-framerate", String(fps), "-i", path.join(tmp, "%04d.png"),
    "-vf", `scale=${width}:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=256:stats_mode=full[p];` +
      "[b][p]paletteuse=dither=none:diff_mode=rectangle",
    "-loop", "0", out], { stdio: "inherit" });
  fs.rmSync(tmp, { recursive: true });
  console.log(out, Math.round(fs.statSync(out).size / 1024), "KB");
})();
