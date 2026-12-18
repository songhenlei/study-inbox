// Run from the repository with Node and the project's existing Playwright + Edge.
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require(process.env.PLAYWRIGHT_PACKAGE ||
  "../.venv/Lib/site-packages/playwright/driver/package");

const svg = fs.readFileSync(path.join(__dirname, "coursesail.svg"), "utf8");
const icons = path.join(__dirname, "../web/icons");
const catalog = path.join(__dirname, "../ios/StudyInbox/Assets.xcassets");
const res = path.join(__dirname, "../android/app/src/main/res");

function write(file, bytes) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, bytes);
}

// ICONDIR + ICONDIRENTRYs followed by the original, individually rendered PNGs.
function ico(frames) {
  const header = Buffer.alloc(6 + 16 * frames.length);
  header.writeUInt16LE(1, 2);
  header.writeUInt16LE(frames.length, 4);
  let offset = header.length;
  for (const [i, png] of frames.entries()) {
    const entry = 6 + i * 16;
    const size = png.readUInt32BE(16);
    header[entry] = header[entry + 1] = size === 256 ? 0 : size;
    header.writeUInt16LE(1, entry + 4);
    header.writeUInt16LE(32, entry + 6);
    header.writeUInt32LE(png.length, entry + 8);
    header.writeUInt32LE(offset, entry + 12);
    offset += png.length;
  }
  return Buffer.concat([header, ...frames]);
}

async function render(page, size, shape = "rounded") {
  await page.setViewportSize({ width: size, height: size });
  await page.evaluate(async ({ svg, size, shape }) => {
    const doc = new DOMParser().parseFromString(svg, "image/svg+xml");
    const tile = doc.getElementById("tile");
    if (shape === "square") tile.removeAttribute("rx");
    if (shape === "foreground") {
      tile.remove();
      // Android's adaptive mask shows the centre 72dp of a 108dp canvas.
      doc.getElementById("sails").setAttribute("transform", "translate(20.48 20.48) scale(.68)");
    }
    const image = new Image();
    image.src = "data:image/svg+xml," + encodeURIComponent(doc.documentElement.outerHTML);
    await image.decode();
    const canvas = document.querySelector("canvas");
    canvas.width = canvas.height = size;
    const large = document.createElement("canvas");
    large.width = large.height = Math.min(size * 4, 2048);
    large.getContext("2d").drawImage(image, 0, 0, large.width, large.height);
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(large, 0, 0, size, size);
  }, { svg, size, shape });
  const png = await page.screenshot({ omitBackground: shape !== "square" });
  if (png[25] !== (shape === "square" ? 2 : 6)) throw Error("Unexpected PNG colour type");
  return png;
}

async function preview(page, images) {
  const src = size => "data:image/png;base64," + images.get(size).toString("base64");
  await page.setViewportSize({ width: 1000, height: 460 });
  const panel = `<section>
    <header><strong>课帆</strong> CourseSail</header>
    <img src="${src(192)}" alt="">
    <footer>${[64, 48, 32, 16].map(s => `<figure><img src="${src(s)}" alt=""><figcaption>${s} px</figcaption></figure>`).join("")}</footer>
  </section>`;
  await page.setContent(`<style>
    body { margin:0; display:flex; font:600 22px "Segoe UI", sans-serif }
    section { width:50%; background:#F2F2F7; color:#1C1C1E; text-align:center; height:460px }
    section + section { color:#F2F2F7; background:#1C1C1E }
    header { display:flex; align-items:center; justify-content:center; gap:12px; height:90px }
    strong { font:700 24px "Microsoft YaHei", sans-serif; letter-spacing:2px }
    footer { display:flex; align-items:end; justify-content:center; gap:28px; margin-top:32px }
    figure { width:64px; margin:0 }
    figcaption { margin-top:12px; font-size:14px; opacity:.76 }
  </style>${panel}${panel}`);
  write(path.join(__dirname, "preview.png"), await page.screenshot());
}

async function main() {
  const browser = await chromium.launch({ channel: "msedge" });
  try {
    const page = await browser.newPage({ deviceScaleFactor: 1 });
    await page.setContent('<body style="margin:0"><canvas style="display:block"></canvas>');
    const images = new Map();
    const frames = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256];
    for (const n of [...frames, 72, 144, 180, 192, 512, 1024]) images.set(n, await render(page, n));
    for (const n of [16, 32, 48, 64, 128, 180, 192, 256, 512, 1024]) {
      write(path.join(icons, `coursesail-${n}.png`), images.get(n));
    }
    write(path.join(icons, "coursesail.ico"), ico(frames.map(n => images.get(n))));
    write(path.join(icons, "apple-touch-icon.png"), await render(page, 180, "square"));
    write(path.join(catalog, "AppIcon.appiconset/AppIcon.png"), await render(page, 1024, "square"));
    write(path.join(catalog, "CourseSail.imageset/CourseSail.png"), images.get(128));
    write(path.join(res, "drawable-xxxhdpi/coursesail.png"), images.get(128));
    for (const [density, n] of Object.entries({ mdpi:48, hdpi:72, xhdpi:96, xxhdpi:144, xxxhdpi:192 })) {
      write(path.join(res, `mipmap-${density}/ic_launcher.png`), images.get(n));
    }
    write(path.join(res, "drawable-xxxhdpi/ic_launcher_foreground.png"), await render(page, 432, "foreground"));
    await preview(page, images);
  } finally {
    await browser.close();
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
