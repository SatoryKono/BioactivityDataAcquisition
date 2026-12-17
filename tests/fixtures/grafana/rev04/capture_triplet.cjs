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
const html = path.join(__dirname, spec.html);
const fixtureURL = pathToFileURL(html).href;
const sha256 = (value) => createHash('sha256').update(value).digest('hex');

const fixedFont = 'DejaVu Sans Mono';
const fontconfig = path.join(__dirname, 'fontconfig-rev04.conf');
const linux = process.platform === 'linux';
const browserEnv = linux ? { ...process.env, FONTCONFIG_FILE: fontconfig } : process.env;
const expectedFontSha256 = '54bf827eb99404e8f430c330ad30f063334f637eba0109b6a18d4f566a8e9dd8';
const chromiumArgs = ['--force-color-profile=srgb', '--hide-scrollbars', '--disable-gpu'];

async function settled(page) {
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
  });
  await page.mouse.move(0, 0);
}

async function capture(browserPath, directory, source) {
  const browser = await chromium.launch({
    executablePath: browserPath,
    headless: true,
    args: chromiumArgs,
    env: browserEnv,
  });
  try {
    assert.equal(browser.version(), spec.chromium, 'Pinned screenshot browser');
    fs.mkdirSync(directory);
    const context = await browser.newContext({
      viewport: { width: spec.viewport[0], height: spec.viewport[1] },
      deviceScaleFactor: spec.deviceScaleFactor,
      locale: spec.locale,
      timezoneId: spec.timezone,
      reducedMotion: 'reduce',
      serviceWorkers: 'block',
    });
    // This render uses the vendored HTML and its embedded fonts exclusively.
    await context.route(/^https?:/, (route) => route.abort());
    const page = await context.newPage();
    page.setDefaultTimeout(60000);
    const cdp = await context.newCDPSession(page);
    await cdp.send('Page.setFontFamilies', { fontFamilies: { fixed: fixedFont } });
    await page.clock.setFixedTime(new Date(scenario.now));
    let previous = null;
    const frames = {};
    for (const [name, frame] of Object.entries(spec.frames)) {
      if (frame.fullPage) {
        assert.deepEqual(previous, { route: frame.route, theme: frame.theme });
      } else {
        await page.goto('about:blank');
        await page.goto(fixtureURL + frame.route, { waitUntil: 'load' });
        await settled(page);
        const light = await page.evaluate(() => document.body.classList.contains('light'));
        if (light !== (frame.theme === 'light')) {
          // A pointer click would scroll the header into view, leaving the evidence panel.
          const scrollY = await page.evaluate(() => window.scrollY);
          await page.locator('#theme').evaluate(button => button.click());
          await settled(page);
          assert.equal(await page.evaluate(() => window.scrollY), scrollY, name);
        }
      }
      await settled(page);
      const url = new URL(page.url());
      assert.equal(url.search + url.hash, frame.route, name);
      const actual = await page.evaluate((id) => {
        const target = id && document.getElementById(id);
        let expanded = null;
        if (target?.matches('details')) {
          expanded = target.open;
        } else if (target) {
          const bounds = target.getBoundingClientRect();
          expanded = bounds.height > 0 && bounds.top >= 0 && bounds.top < innerHeight;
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
      assert.deepEqual(actual, {
        width: spec.viewport[0], height: spec.viewport[1], dpr: spec.deviceScaleFactor,
        zoom: 1, light: frame.theme === 'light', expanded: frame.expanded ? true : null,
      }, name);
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
    fs.writeFileSync(path.join(directory, 'capture-receipt.json'),
      JSON.stringify({ ...source, session: randomUUID(), browser: browser.version(), frames }, null, 2) + '\n');
  } finally {
    await browser.close();
  }
}

async function main() {
  const [binary, output, sourceCommit] = process.argv.slice(2);
  assert.ok(binary && output, 'Usage: node capture_triplet.cjs CHROMIUM NEW_OUTPUT_DIR [SOURCE_COMMIT]');
  const browserPath = path.resolve(binary);
  assert.equal(sha256(fs.readFileSync(html)), spec.sha256, 'Immutable design reference');
  const gitDirectory = process.env.BIOETL_REV04_GIT_DIR;
  const gitArgs = gitDirectory ? ['--git-dir', gitDirectory] : [];
  // Do not search the caller's PATH when resolving the repository revision.
  const git = process.platform === 'win32' ? 'C:/Program Files/Git/cmd/git.exe' : '/usr/bin/git';
  const commit = sourceCommit ?? execFileSync(git, [...gitArgs, 'rev-parse', 'HEAD'], {
    cwd: __dirname, encoding: 'utf8', timeout: 15000,
  }).trim();
  assert.match(commit, /^[a-f0-9]{40}$/);
  let fixedFontSha256 = null;
  if (linux) {
    const filename = execFileSync('/usr/bin/fc-match', ['-f', '%{file}', fixedFont], {
      encoding: 'utf8', timeout: 15000, env: browserEnv,
    }).trim();
    fixedFontSha256 = sha256(fs.readFileSync(filename));
    assert.equal(fixedFontSha256, expectedFontSha256, 'Pinned monospace font file');
  }
  const source = {
    commit,
    commitSource: sourceCommit ? 'host' : 'git',
    chromiumArgs,
    fixedFont,
    fixedFontSha256,
    fontconfigSha256: linux ? sha256(fs.readFileSync(fontconfig)) : null,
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
  };
  fs.mkdirSync(output);
  for (let i = 1; i <= 3; i++)
    await capture(browserPath, path.join(output, 'capture-' + i), source);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
