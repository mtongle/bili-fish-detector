'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {execFileSync} = require('node:child_process');
const root = path.resolve(__dirname, '..');
const repo = path.resolve(root, '..');
const src = path.join(root, 'src');
const dist = path.join(root, 'dist');
const shared = path.join(repo, 'browser-extension', 'src');
const meta = JSON.parse(fs.readFileSync(path.join(src, 'metadata.json'), 'utf8'));
const pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'));
if (meta.version !== pkg.version) throw new Error('metadata version != package.json version');
const files = [
  path.join(shared, 'shared.js'),
  path.join(shared, 'selectors.js'),
  path.join(shared, 'controller.js'),
  path.join(src, 'gm-storage.js'),
  path.join(src, 'client.js'),
  path.join(src, 'settings-ui.js'),
  path.join(src, 'main.js')
];
const parts = files.map(file => {
  const rel = path.relative(repo, file).split(path.sep).join('/');
  const body = fs.readFileSync(file, 'utf8').replace(/\r\n/g, '\n').replace(/\s+$/, '');
  return '// ---- ' + rel + ' ----\n' + body + '\n';
});
const trailer = `// ---- auto start (document-idle) ----
(function () {
  'use strict';
  if (typeof GM_getValue !== 'function' || typeof GM_setValue !== 'function') {
    console.warn('[bili-fish] 需要支持 GM_getValue/GM_setValue 的用户脚本管理器（如 Tampermonkey 或 Violentmonkey）。');
    return;
  }
  const boot = () => {
    try { BiliFishMain.start({document, window}); }
    catch (error) { console.error('[bili-fish] 启动失败：' + (error && error.message ? error.message : 'unknown')); }
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot, {once: true});
  else boot();
})();
`;
const header = [
  '// ==UserScript==',
  '// @name         ' + meta.name,
  '// @namespace    ' + meta.namespace,
  '// @version      ' + meta.version,
  '// @description  ' + meta.description,
  '// @author       ' + meta.author,
  '// @license      ' + meta.license,
  '// @copyright    ' + meta.copyright,
  '// @homepageURL  ' + meta.namespace,
  '// @match        ' + meta.match,
  '// @run-at       ' + meta.runAt,
  '// @noframes',
  ...meta.grants.map(grant => '// @grant        ' + grant),
  ...meta.connects.map(host => '// @connect      ' + host),
  '// ==/UserScript==',
  ''
].join('\n');
const bundle = header + '\n' + parts.join('\n') + '\n' + trailer;
// Static release gates: no bare require, no eval, no page-visible storage, no CDN code.
for (const [pattern, label] of [[/[^.\w]require\s*\(/, 'bare require()'], [/\beval\s*\(/, 'eval()'],
  [/\bnew Function\s*\(/, 'new Function()'], [/\blocalStorage\s*[.[]/, 'page localStorage'],
  [/\bsessionStorage\s*[.[]/, 'page sessionStorage'], [/cdn\.|unpkg\.com|jsdelivr/, 'external CDN reference']]) {
  if (pattern.test(bundle)) throw new Error('forbidden in userscript bundle: ' + label);
}
if (!/@match\s+https:\/\/www\.bilibili\.com\/video\/\*/m.test(header)) throw new Error('match scope missing');
if (!/@grant\s+GM_xmlhttpRequest/m.test(header)) throw new Error('GM_xmlhttpRequest grant missing');
if (!/@connect\s+127\.0\.0\.1/m.test(header) || !/@connect\s+localhost/m.test(header)) throw new Error('connect allowlist missing');
fs.rmSync(dist, {recursive: true, force: true});
fs.mkdirSync(dist, {recursive: true});
const artifact = path.join(dist, 'bili-fish-detector.user.js');
fs.writeFileSync(artifact, bundle, 'utf8');
const sha256 = crypto.createHash('sha256').update(fs.readFileSync(artifact)).digest('hex');
const zip = path.join(dist, 'bili-fish-userscript-' + meta.version + '.zip');
const python = [
  'import pathlib,sys,zipfile',
  'artifact=pathlib.Path(sys.argv[1]); readme=pathlib.Path(sys.argv[2]); archive=pathlib.Path(sys.argv[3]); name=sys.argv[4]',
  'lic=pathlib.Path(sys.argv[5]); notices=pathlib.Path(sys.argv[6])',
  'with zipfile.ZipFile(archive,"w",zipfile.ZIP_DEFLATED,compresslevel=9) as z:',
  '  for path,arc in sorted([(artifact,name),(readme,"README.md"),(lic,"LICENSE"),(notices,"THIRD_PARTY_NOTICES.md")],key=lambda item:item[1]):',
  '    info=zipfile.ZipInfo(arc,(2020,1,1,0,0,0)); info.compress_type=zipfile.ZIP_DEFLATED',
  '    info.external_attr=(0o100644 & 0xffff)<<16; z.writestr(info,path.read_bytes())',
  'with zipfile.ZipFile(archive) as z:',
  '  names=z.namelist(); assert names==sorted(names), names; assert z.testzip() is None; assert name in names'
].join('\n');
execFileSync('python3', ['-c', python, artifact, path.join(root, 'README.md'), zip, path.basename(artifact),
  path.join(repo, 'LICENSE'), path.join(repo, 'THIRD_PARTY_NOTICES.md')], {stdio: 'inherit'});
const sourceSha = execFileSync('git', ['-C', repo, 'rev-parse', 'HEAD'], {encoding: 'utf8'}).trim();
const report = {version: meta.version, artifact, archive: zip, sha256, bytes: fs.statSync(artifact).size,
  sourceCommit: sourceSha, parts: files.map(file => path.relative(repo, file).split(path.sep).join('/')),
  grants: meta.grants, connects: meta.connects, match: meta.match};
console.log(JSON.stringify(report, null, 2));
fs.writeFileSync(path.join(dist, 'build-report.json'), JSON.stringify(report, null, 2) + '\n');
