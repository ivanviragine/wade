// Exercise the actual updaters bundled in the pinned Release Please action.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const engine = process.env.RELEASE_PLEASE_MODULE;
if (!engine) throw new Error('Set RELEASE_PLEASE_MODULE to the installed release-please package');
const { Version } = require(path.join(engine, 'build/src/version.js'));
const { Generic } = require(path.join(engine, 'build/src/updaters/generic.js'));
const { GenericToml } = require(path.join(engine, 'build/src/updaters/generic-toml.js'));
const { PyProjectToml } = require(path.join(engine, 'build/src/updaters/python/pyproject-toml.js'));
const toml = require(require.resolve('@iarna/toml', { paths: [engine] }));
const root = path.resolve(__dirname, '..');
const read = name => fs.readFileSync(path.join(root, name), 'utf8');
const config = JSON.parse(read('release-please-config.json'));
const original = toml.parse(read('pyproject.toml'));
const version = Version.parse('99.98.97');
const updated = toml.parse(new PyProjectToml({ version }).updateContent(read('pyproject.toml')));
assert.equal(updated.project.version, version.toString());
const extra = config.packages['.']['extra-files'];
const init = extra.find(item => item.type === 'generic' && item.path.endsWith('/__init__.py'));
assert.ok(init, 'Explicit package version updater is required');
const initText = new Generic({ version }).updateContent(read(init.path));
assert.match(initText, /__version__\s*=\s*"99\.98\.97"/);
const lock = extra.find(item => item.type === 'toml' && item.path === 'uv.lock');
assert.ok(lock, 'Explicit lockfile updater is required');
const before = toml.parse(read('uv.lock'));
const afterText = new GenericToml(lock.jsonpath, version).updateContent(read('uv.lock'));
const after = toml.parse(afterText);
const own = after.package.filter(item => item.name === original.project.name);
assert.equal(own.length, 1);
assert.equal(own[0].version, version.toString(), 'The configured JSONPath must actually update uv.lock');
for (const item of before.package) {
  if (item.name === original.project.name) item.version = version.toString();
}
assert.deepEqual(after, before, 'Release preparation must preserve all dependency resolutions');
assert.equal(config.draft, true, 'Public release notes follow verified PyPI publication');
assert.equal(config['force-tag-creation'], true, 'A draft alone does not create the publishing tag');
async function verifyBundledEngine() {
  const workflow = read('.github/workflows/auto-version.yml');
  const match = workflow.match(/uses: googleapis\/release-please-action@([a-f0-9]{40})/);
  assert.ok(match, 'The release action must use an immutable commit');
  let lock;
  if (process.env.RELEASE_PLEASE_BUNDLE_LOCK) {
    lock = JSON.parse(fs.readFileSync(process.env.RELEASE_PLEASE_BUNDLE_LOCK, 'utf8'));
  } else {
    const url = 'https://raw.githubusercontent.com/googleapis/release-please-action/' +
      match[1] + '/package-lock.json';
    const response = await fetch(url, { signal: AbortSignal.timeout(20000) });
    assert.ok(response.ok, 'Could not inspect the pinned action bundle');
    lock = await response.json();
  }
  const installed = JSON.parse(fs.readFileSync(path.join(engine, 'package.json'), 'utf8'));
  assert.equal(installed.version, lock.packages['node_modules/release-please'].version,
    'CI must exercise the exact engine in the pinned action; update the npm pin too');
  assert.ok(workflow.includes('release-please@' + installed.version),
    'The manual override CLI must use the matching engine too');
  // Exercise the actual SDK path: draft creation must also create the tag and
  // bind the draft to the full merge SHA, rather than a moving branch name.
  const { GitHubApi } = require(path.join(engine, 'build/src/github-api.js'));
  const sha = 'a'.repeat(40);
  const requests = [];
  const api = new GitHubApi({
    repository: { owner: 'test', repo: 'test', defaultBranch: 'main' },
    octokitAPIs: { octokit: {
      git: { createRef: async request => { requests.push(['tag', request]); } },
      repos: { createRelease: async request => {
        requests.push(['draft', request]);
        return { data: { id: 1, ...request } };
      } },
    } },
  });
  await api.createRelease({ tag: 'v99.98.97', sha, notes: 'Reviewed notes' },
    { draft: config.draft, forceTag: config['force-tag-creation'] });
  assert.equal(requests[0][0], 'tag');
  assert.equal(requests[0][1].sha, sha);
  assert.equal(requests[0][1].ref, 'refs/tags/v99.98.97');
  assert.equal(requests[1][1].draft, true);
  assert.equal(requests[1][1].target_commitish, sha);
  // Unlike the action's manifest path, the CLI forwards --release-as. Exercise
  // its real parser and manifest loader, replacing only network and mutations.
  const { GitHub } = require(path.join(engine, 'build/src/github.js'));
  const { Manifest } = require(path.join(engine, 'build/src/manifest.js'));
  const { parser } = require(path.join(engine, 'build/src/bin/release-please.js'));
  const originalCreate = GitHub.create;
  const originalCreatePRs = Manifest.prototype.createPullRequests;
  const tokenDirectory = fs.mkdtempSync(path.join(os.tmpdir(), 'release-cli-contract-'));
  const tokenPath = path.join(tokenDirectory, 'token');
  fs.writeFileSync(tokenPath, 'contract-test-token\n', { mode: 0o600 });
  let overrideChecked = false;
  GitHub.create = async options => {
    assert.equal(options.token, 'contract-test-token',
      'The CLI must read the token file before authenticating');
    return {
      repository: { owner: 'test', repo: 'test', defaultBranch: 'main' },
      getFileJson: async filename => JSON.parse(read(filename)),
    };
  };
  Manifest.prototype.createPullRequests = async function () {
    const actual = this.repositoryConfig['.'];
    assert.equal(actual.releaseAs, version.toString());
    assert.equal(actual.packageName, original.project.name);
    assert.equal(actual.draft, true);
    assert.equal(actual.forceTag, true);
    overrideChecked = true;
    return [];
  };
  try {
    await parser.parseAsync(['release-pr', '--repo-url', 'test/test',
      '--target-branch', 'main', '--release-as', version.toString(), '--token', tokenPath]);
    assert.ok(overrideChecked, 'The CLI must load a manifest with the requested version');
  } finally {
    GitHub.create = originalCreate;
    Manifest.prototype.createPullRequests = originalCreatePRs;
    fs.rmSync(tokenDirectory, { recursive: true, force: true });
  }
  console.log('Pinned engine, version updaters, override and draft/tag lifecycle checks passed');
}
verifyBundledEngine().catch(error => { console.error(error); process.exitCode = 1; });
