/**
 * Capture three independent offline-reference rev.04 sessions on pinned Chromium.
 * Each session uses a fresh browser process, fixed clock, and network isolation.
 */
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const { createHash, randomUUID } = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require('playwright');

const spec = require('./capture.json');
const scenario = require('./scenarios/rev04.json');
const htmlPath = path.join(__dirname, spec.html);
const fixtureURL = pathToFileURL(htmlPath).href;
const chromiumArgs = [
  '--force-color-profile=srgb',
  '--hide-scrollbars',
  '--disable-gpu',
];

function sha256(value) {
  return createHash('sha256').update(value).digest('hex');
}

async function settle(page) {
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise((done) =>
      requestAnimationFrame(() => requestAnimationFrame(done)),
    );
  });
  await page.mouse.move(0, 0);
}

async function captureSession(browserPath, directory, provenance) {
  const previousFontconfig = process.env.FONTCONFIG_FILE;
  // Pin grayscale AA so Linux LCD subpixel settings cannot drift from references.
  process.env.FONTCONFIG_FILE = path.join(__dirname, 'fontconfig-rev04.conf');
  const browser = await chromium.launch({
    executablePath: browserPath,
    headless: true,
    args: chromiumArgs,
  });
  try {
    assert.equal(browser.version(), spec.chromium, 'Pinned Chromium version');
    fs.mkdirSync(directory, { recursive: false });
    const context = await browser.newContext({
      viewport: { width: spec.viewport[0], height: spec.viewport[1] },
      deviceScaleFactor: spec.deviceScaleFactor,
      locale: spec.locale,
      timezoneId: spec.timezone,
      reducedMotion: 'reduce',
      serviceWorkers: 'block',
    });
    // Offline fixture: refuse any remote fetch that could alter fonts or data.
    await context.route(/^https?:/, (route) => route.abort());
    const page = await context.newPage();
    page.setDefaultTimeout(60000);
    await page.clock.setFixedTime(new Date(scenario.now));

    const frames = {};
    let previous = null;
    for (const [name, frame] of Object.entries(spec.frames)) {
      if (frame.fullPage) {
        assert.deepEqual(previous, { route: frame.route, theme: frame.theme });
      } else {
        await page.goto('about:blank');
        await page.goto(fixtureURL + frame.route, { waitUntil: 'load' });
        await settle(page);
        const isLight = await page.evaluate(() =>
          document.body.classList.contains('light'),
        );
        if (isLight !== (frame.theme === 'light')) {
          // Pointer clicks scroll #theme into view and leave Evidence/History.
          const scrollY = await page.evaluate(() => window.scrollY);
          await page.locator('#theme').evaluate((button) => button.click());
          await settle(page);
          assert.equal(
            await page.evaluate(() => window.scrollY),
            scrollY,
            `${name}: theme toggle must not scroll`,
          );
        }
      }
      await settle(page);
      const url = new URL(page.url());
      assert.equal(url.search + url.hash, frame.route, name);
      const actual = await page.evaluate((expandedId) => {
        const target = expandedId && document.getElementById(expandedId);
        let expanded = null;
        if (target?.matches('details')) {
          expanded = target.open;
        } else if (target) {
          const bounds = target.getBoundingClientRect();
          expanded =
            bounds.height > 0 && bounds.top >= 0 && bounds.top < innerHeight;
        }
        return {
          width: innerWidth,
          height: innerHeight,
          dpr: devicePixelRatio,
          zoom: visualViewport.scale,
          light: document.body.classList.contains('light'),
          expanded,
        };
      }, frame.expanded);
      assert.deepEqual(
        actual,
        {
          width: spec.viewport[0],
          height: spec.viewport[1],
          dpr: spec.deviceScaleFactor,
          zoom: 1,
          light: frame.theme === 'light',
          expanded: frame.expanded ? true : null,
        },
        name,
      );
      const png = await page.screenshot({
        path: path.join(directory, name),
        fullPage: frame.fullPage,
        animations: 'disabled',
        caret: 'hide',
        scale: 'device',
      });
      frames[name] = { sha256: sha256(png), route: frame.route, ...actual };
      previous = { route: frame.route, theme: frame.theme };
    }

    fs.writeFileSync(
      path.join(directory, 'capture-receipt.json'),
      JSON.stringify(
        {
          ...provenance,
          session: randomUUID(),
          browser: browser.version(),
          frames,
        },
        null,
        2,
      ) + '\n',
    );
  } finally {
    await browser.close();
    if (previousFontconfig === undefined) {
      delete process.env.FONTCONFIG_FILE;
    } else {
      process.env.FONTCONFIG_FILE = previousFontconfig;
    }
  }
}

async function main() {
  const [binary, output, sourceCommit] = process.argv.slice(2);
  assert.ok(
    binary && output,
    'Usage: node capture_triplet.cjs CHROMIUM NEW_OUTPUT_DIR [SOURCE_COMMIT]',
  );
  const browserPath = path.resolve(binary);
  assert.equal(
    sha256(fs.readFileSync(htmlPath)),
    spec.sha256,
    'Immutable design reference HTML',
  );

  const gitDirectory = process.env.BIOETL_REV04_GIT_DIR;
  const gitArgs = gitDirectory ? ['--git-dir', gitDirectory] : [];
  // Fixed Git path avoids PATH-injected binaries (security note S4036).
  const git =
    process.platform === 'win32'
      ? 'C:/Program Files/Git/cmd/git.exe'
      : '/usr/bin/git';
  const commit =
    sourceCommit ??
    execFileSync(git, [...gitArgs, 'rev-parse', 'HEAD'], {
      cwd: __dirname,
      encoding: 'utf8',
      timeout: 15000,
    }).trim();
  assert.match(commit, /^[a-f0-9]{40}$/);

  const provenance = {
    commit,
    commitSource: sourceCommit ? 'host' : 'git',
    chromiumArgs,
    profile: 'offline-reference',
    fixtureSha256: spec.sha256,
    clock: scenario.now,
    locale: spec.locale,
    timezone: spec.timezone,
    authenticatedRole: null,
    intendedRole: 'Viewer',
    platform: process.platform,
    osRelease: os.release(),
    architecture: process.arch,
    browserSha256: sha256(fs.readFileSync(browserPath)),
    assets: 'Embedded Inter and system monospace',
    fontconfig: 'fontconfig-rev04.conf',
  };

  fs.mkdirSync(output, { recursive: false });
  for (let index = 1; index <= 3; index += 1) {
    await captureSession(
      browserPath,
      path.join(output, `capture-${index}`),
      provenance,
    );
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
