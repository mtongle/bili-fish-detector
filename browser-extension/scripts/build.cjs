'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const root = path.resolve(__dirname, '..');
const source = path.join(root, 'src');
const dist = path.join(root, 'dist');
const unpacked = path.join(dist, 'unpacked');
const manifest = JSON.parse(fs.readFileSync(path.join(source, 'manifest.json'), 'utf8'));
if (manifest.manifest_version !== 3 || JSON.stringify(manifest.permissions) !== '["storage"]') throw new Error('manifest version or permissions mismatch');
if (!manifest.action || manifest.action.default_title !== '本地评论助手：设置与隐私') throw new Error('toolbar action entry missing');
if (!manifest.options_ui || manifest.options_ui.page !== 'options.html') throw new Error('options page entry missing');
if (JSON.stringify(manifest.host_permissions) !== '["http://127.0.0.1/*","http://localhost/*"]') throw new Error('host permission allowlist mismatch');
for (const match of manifest.content_scripts.flatMap(item => item.matches)) if (match !== 'https://www.bilibili.com/video/*') throw new Error('unexpected content match: ' + match);
fs.rmSync(unpacked, {recursive: true, force: true});
fs.mkdirSync(unpacked, {recursive: true});
for (const entry of fs.readdirSync(source, {withFileTypes: true})) {
  const input = path.join(source, entry.name);
  const output = path.join(unpacked, entry.name);
  if (entry.isDirectory()) fs.cpSync(input, output, {recursive: true});
  else fs.copyFileSync(input, output);
}
JSON.parse(fs.readFileSync(path.join(unpacked, 'manifest.json'), 'utf8'));
// The MIT license and dependency inventory travel with every distributed copy.
for (const name of ['LICENSE', 'THIRD_PARTY_NOTICES.md']) {
  fs.copyFileSync(path.join(root, '..', name), path.join(unpacked, name));
}
const python = [
  'import pathlib,sys,zipfile,json',
  'folder=pathlib.Path(sys.argv[1]); archive=pathlib.Path(sys.argv[2])',
  'with zipfile.ZipFile(archive,"w",zipfile.ZIP_DEFLATED,compresslevel=9) as z:',
  '  for p in sorted(folder.rglob("*")):',
  '    if p.is_file():',
  '      info=zipfile.ZipInfo(p.relative_to(folder).as_posix(),(2020,1,1,0,0,0))',
  '      info.compress_type=zipfile.ZIP_DEFLATED; info.external_attr=(0o100644 & 0xffff)<<16',
  '      z.writestr(info,p.read_bytes())',
  'with zipfile.ZipFile(archive) as z:',
  '  names=z.namelist(); assert names==sorted(names), names; assert "manifest.json" in names; assert z.testzip() is None',
  '  assert json.loads(z.read("manifest.json"))["manifest_version"]==3',
  'print("ZIP_ENTRIES="+",".join(names))'
].join('\n');
const archive = path.join(dist, 'bili-fish-browser-extension.zip');
execFileSync('python3', ['-c', python, unpacked, archive], {stdio: 'inherit'});
const hash = execFileSync('shasum', ['-a', '256', archive], {encoding: 'utf8'}).trim().split(/\s+/)[0];
const sourceSha = execFileSync('git', ['-C', path.resolve(root, '..'), 'rev-parse', 'HEAD'], {encoding: 'utf8'}).trim();
const result = {manifestVersion: manifest.manifest_version, unpacked, archive, sha256: hash, sourceCommit: sourceSha,
  files: fs.readdirSync(unpacked).sort()};
console.log(JSON.stringify(result, null, 2));
fs.writeFileSync(path.join(dist, 'build-report.json'), JSON.stringify(result, null, 2) + '\n');
