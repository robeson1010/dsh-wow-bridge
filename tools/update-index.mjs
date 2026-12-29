// node tools/update-index.mjs [--check]
// Rebuilds index.json at the repository root: the DSH plugin index (format 1) for the Plugins > Discover tab of DSH
// 0.3+. Players add this repository as an index source (https://github.com/robeson1010/dsh-wow-bridge); DSH reads
// index.json on the default branch, lists the versions below and installs one as
// git+https://github.com/<owner>/<repo>.git#<commit>&path:/dsh-web.
// One version per release tag vX.Y.Z (from MIN_VERSION on): the tag's commit, its commit time, and the engines.dsh of
// dsh-web/package.json at that commit. A tag whose package.json says another version is an error.
// The icon is market/icon.svg, inlined: DSH resolves no relative icon in a Git index (data: URL or absolute https only).
// Release order: commit the version bump, tag it vX.Y.Z, run this script, commit index.json, push main and the tag.
// --check: exit 1 when index.json is not what this script would write (it writes nothing).
// When DSH is installed, the index is also checked with DSH's own validator (@deepseek-ai/dsh-plugin-market-index).
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const INDEX_FILE = path.join(ROOT, 'index.json');
const ICON_FILE = path.join(ROOT, 'market', 'icon.svg');
const PKG_DIR = 'dsh-web';
// 0.5.0 registered a DSH workspace on every start (fixed in 0.5.1): never offer it.
const MIN_VERSION = '0.5.1';
const MAX_ICON_BYTES = 32 * 1024;

const git = (...args) => execFileSync('git', args, { cwd: ROOT, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();

function semverKey(v) {
  const m = /^(\d+)\.(\d+)\.(\d+)$/.exec(v);
  return m ? [+m[1], +m[2], +m[3]] : null;
}
const cmp = (a, b) => { for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] - b[i]; return 0; };

function repoUrl(pkg) {
  const url = typeof pkg.repository === 'string' ? pkg.repository : pkg.repository?.url;
  const m = /github\.com[/:]([^/]+)\/([^/#]+?)(?:\.git)?$/i.exec(String(url ?? ''));
  if (!m) throw new Error(`${PKG_DIR}/package.json has no GitHub repository url`);
  return `https://github.com/${m[1]}/${m[2]}`;
}

function versions() {
  const min = semverKey(MIN_VERSION);
  const out = [];
  for (const tag of git('tag', '--list', 'v*').split(/\r?\n/).filter(Boolean)) {
    const key = semverKey(tag.slice(1));
    if (!key || cmp(key, min) < 0) continue;
    const commit = git('rev-list', '-n', '1', tag);
    let pkg;
    try { pkg = JSON.parse(git('show', `${commit}:${PKG_DIR}/package.json`)); } catch { throw new Error(`${tag}: no ${PKG_DIR}/package.json`); }
    if (pkg.version !== tag.slice(1)) throw new Error(`${tag}: ${PKG_DIR}/package.json says ${pkg.version}`);
    const v = {
      version: pkg.version,
      publishTimestamp: Number(git('log', '-1', '--format=%ct', commit)),
      source: { type: 'git', url: repoUrl(pkg), commit, path: PKG_DIR },
    };
    if (typeof pkg.engines?.dsh === 'string') v.engines = { dsh: pkg.engines.dsh };
    out.push({ key, v });
  }
  if (!out.length) throw new Error(`no release tags v${MIN_VERSION} or newer`);
  return out.sort((a, b) => cmp(b.key, a.key)).map((x) => x.v);
}

function build() {
  const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, PKG_DIR, 'package.json'), 'utf8'));
  const svg = fs.readFileSync(ICON_FILE);
  if (svg.length > MAX_ICON_BYTES) throw new Error(`market/icon.svg is over ${MAX_ICON_BYTES} bytes`);
  const repo = repoUrl(pkg);
  return {
    format: 1,
    title: { en: 'WoW Forever plugins by 加拿大雨姐', zh: '魔兽世界：无限 插件（加拿大雨姐）' },
    description: {
      en: 'DSH plugins for World of Warcraft Forever.',
      zh: '《魔兽世界：无限》的 DSH 插件。',
    },
    plugins: [{
      name: pkg.name,
      title: { en: 'WoW Forever [DSH] chat', zh: '魔兽世界 [DSH] 频道' },
      description: {
        en: 'Ask your DSH from the World of Warcraft Forever chat box: answers, translation, auction prices and buy/sell picks (EU/US: wowauctions, Umbral Market and Forever AH; CN: wuxianwow), map pins and shopping lists. Installs the DSHChat game addon and a silent voice from its settings page.',
        zh: pkg.description,
      },
      icon: `data:image/svg+xml;base64,${svg.toString('base64')}`,
      author: pkg.author,
      homepage: `${repo}#readme`,
      // no `directory`: DSH would then skip the repository README (the package folder has none of its own)
      repository: { url: repo },
      versions: versions(),
    }],
  };
}

async function dshValidate(index) {
  const candidates = [];
  if (process.env.APPDATA) candidates.push(path.join(process.env.APPDATA, 'npm', 'node_modules', '@deepseek-ai', 'dsh', 'node_modules', '@deepseek-ai', 'dsh-plugin-market-index', 'lib', 'index.js'));
  const file = candidates.find((f) => fs.existsSync(f));
  if (!file) return 'DSH not installed here: skipped DSH\'s own index check';
  const { parseMarketIndex } = await import(pathToFileURL(file).href);
  parseMarketIndex(JSON.parse(JSON.stringify(index)), 'https://github.com/robeson1010/dsh-wow-bridge/index.json');
  return 'DSH\'s own index check: ok';
}

const index = build();
const text = `${JSON.stringify(index, null, 2)}\n`;
console.log(await dshValidate(index));
if (process.argv.includes('--check')) {
  const now = fs.existsSync(INDEX_FILE) ? fs.readFileSync(INDEX_FILE, 'utf8') : '';
  if (now !== text) { console.error('index.json is out of date: run node tools/update-index.mjs'); process.exit(1); }
  console.log('index.json is up to date');
} else {
  fs.writeFileSync(INDEX_FILE, text);
  console.log(`index.json: ${index.plugins[0].versions.map((v) => v.version).join(', ')}`);
}
