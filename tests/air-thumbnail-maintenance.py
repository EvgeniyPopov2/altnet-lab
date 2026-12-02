"""Проверить патч PageThumbs, его упаковку и очистку непустого кеша без запуска ВМ."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
ASSEMBLER = runpy.run_path(str(ROOT / "scripts/assemble-ubuntu-browser.py"))
MEMBER = "modules/PageThumbs.sys.mjs"
SOURCE_PATH = "toolkit/components/thumbnails/PageThumbs.sys.mjs"
FIXTURE = Path(__file__).with_name("fixtures") / "page-thumbs-expiration-esr140.mjs"
ORIGINAL_SHA = "f29c81c228c2308e07a7ab4da421b843a41184e7be90c7e444dd93c0e4d7840a"
CANDIDATE_SHA = "b42b0fc0882c2889fb9181ed434be58cedb4cfbf8040f9c51e19dc5674b018e1"
EXCERPT_SHA = "6142405ab921eeb20fc9f1c8ad4bb60f5981074223c6a1b6d8b17b073f6683aa"
original_omni = None


def expiration(source):
    start = source.index("export var PageThumbsExpiration = {")
    end = source.index("\n};", start) + len("\n};")
    return source[start:end] + "\n"


def archive(entries):
    buffer = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(buffer, "w") as out:
        warnings.simplefilter("ignore", UserWarning)  # Отдельный тест дубликата ZIP.
        for name, value in entries:
            out.writestr(name, value)
    return buffer.getvalue()


NODE_CHECKS = r'''
import assert from "node:assert/strict";
const {source,baselineSource}=JSON.parse(await new Promise(resolve=>{
  let data="";process.stdin.setEncoding("utf8");process.stdin.on("data",v=>data+=v);
  process.stdin.on("end",()=>resolve(data));
}));
function make(source, scenario) {
  const calls={io:[],posts:[],filters:[],errors:[],registered:[]};
  let release;
  const pending=new Promise(resolve=>{release=resolve;});
  const lazy={PageThumbsStorageService:{path:"private-cache-path",getLeafNameForURL:url=>"leaf-"+url},
    gUpdateTimerManager:{registerTimer:(...args)=>calls.registered.push(args)}};
  const IOUtils={getChildren:(path,options)=>{
    calls.io.push({path,options});
    if(scenario==="throw")throw new Error("private-path-error");
    if(scenario==="reject")return Promise.reject(new Error("private-path-error"));
    return pending;
  }};
  const PageThumbsWorker={post:(method,args)=>{calls.posts.push({method,args});return Promise.resolve(true);}};
  const log={error:(...args)=>calls.errors.push(args)};
  const expiration=new Function("lazy","IOUtils","PageThumbsWorker","console",
    "EXPIRATION_INTERVAL_SECS","EXPIRATION_MIN_CHUNK_SIZE",source+";return PageThumbsExpiration;")(
      lazy,IOUtils,PageThumbsWorker,log,3600,50);
  return {expiration,calls,release};
}
const settle=async()=>{for(let i=0;i<8;i++)await Promise.resolve();};
let checks=0;
for(const name of ["absent","empty"]) {
  const f=make(source,name);
  f.expiration.addFilter(()=>{throw new Error("empty cache must not evaluate filters");});
  assert.equal(f.expiration.notify(),undefined);
  assert.equal(f.calls.posts.length,0);assert.equal(f.calls.io.length,1);
  assert.deepEqual(f.calls.io[0].options,{ignoreAbsent:true});
  f.release([]);await settle();
  assert.equal(f.calls.posts.length,0);assert.equal(f.calls.errors.length,0);checks++;
}
{
  const f=make(source,"nonempty");let delayed;
  f.expiration.addFilter(cb=>{f.calls.filters.push("function");cb(["keep-one"]);});
  f.expiration.addFilter({filterForThumbnailExpiration(cb){f.calls.filters.push("object");delayed=cb;}});
  assert.equal(f.expiration.notify(),undefined);
  assert.deepEqual(f.calls.filters,[]);assert.deepEqual(f.calls.posts,[]);
  f.release(["private-thumbnail-file"]);await settle();
  assert.deepEqual(f.calls.filters,["function","object"]);assert.equal(f.calls.posts.length,0);
  delayed(["keep-two"]);
  assert.deepEqual(f.calls.posts,[{method:"expireFilesInDirectory",args:["private-cache-path",["leaf-keep-one","leaf-keep-two"],50]}]);
  assert.equal(f.calls.errors.length,0);checks++;
}
{
  const f=make(source,"nonempty");f.expiration.notify();f.release(["file"]);await settle();
  assert.deepEqual(f.calls.posts,[{method:"expireFilesInDirectory",args:["private-cache-path",[],50]}]);checks++;
}
for(const scenario of ["throw","reject"]) {
  const f=make(source,scenario);let filtered=false;
  f.expiration.addFilter(()=>{filtered=true;});
  assert.doesNotThrow(()=>f.expiration.notify());await settle();
  assert.equal(filtered,false);assert.equal(f.calls.posts.length,0);assert.equal(f.calls.errors.length,1);
  assert.equal(JSON.stringify(f.calls.errors).includes("private-path-error"),false);checks++;
}
{
  const f=make(source,"nonempty");const filter=()=>{throw new Error("removed");};
  f.expiration.addFilter(filter);f.expiration.removeFilter(filter);f.expiration.init();
  assert.equal(f.calls.registered[0][0],"browser-cleanup-thumbnails");
  assert.equal(f.calls.registered[0][1],f.expiration);assert.equal(f.calls.registered[0][2],3600);
  f.expiration.notify();f.release(["file"]);await settle();assert.equal(f.calls.posts.length,1);checks++;
}
{
  const f=make(baselineSource,"absent");let filtered=false;
  f.expiration.addFilter(cb=>{filtered=true;cb([]);});f.expiration.notify();
  assert.equal(filtered,true);assert.equal(f.calls.io.length,0);assert.equal(f.calls.posts.length,1);checks++;
}
console.log(JSON.stringify({checks,passed:true,baselineInvokesUnneededFilterAndWorker:true}));
'''


class ThumbnailMaintenance(unittest.TestCase):
    def setUp(self):
        self.baseline = FIXTURE.read_bytes()
        self.transform = ASSEMBLER["patch_resource"]

    def test_fixture_is_unmodified_pinned_upstream_excerpt(self):
        self.assertIn(b"Mozilla Public", self.baseline)
        block = expiration(self.baseline.decode("utf-8"))
        self.assertEqual(hashlib.sha256(block.encode()).hexdigest(), EXCERPT_SHA)
        self.assertEqual(ASSEMBLER["GRE"], {MEMBER: SOURCE_PATH})

    def test_changed_source_context_is_rejected(self):
        altered = self.baseline.replace(b"let urls = [];", b"let urls = new Array();")
        with self.assertRaises(ValueError):
            self.transform(altered, SOURCE_PATH)

    def test_ambiguous_source_context_is_rejected(self):
        with self.assertRaises(ValueError):
            self.transform(self.baseline + self.baseline, SOURCE_PATH)

    def test_already_patched_resource_is_rejected(self):
        patched = self.transform(self.baseline, SOURCE_PATH)
        with self.assertRaises(ValueError):
            self.transform(patched, SOURCE_PATH)

    def test_missing_gre_resource_is_rejected_before_bundling(self):
        with self.assertRaises(ValueError):
            ASSEMBLER["modify_omni"](archive([("unrelated", b"kept")]), False, Path("unused"), {})

    def test_duplicate_gre_resource_is_rejected(self):
        raw = archive([(MEMBER, self.baseline), (MEMBER, self.baseline)])
        with self.assertRaises(ValueError):
            ASSEMBLER["modify_omni"](raw, False, Path("unused"), {})

    def test_gre_assembly_applies_shared_patch_and_keeps_other_members(self):
        # Подменяем только несвязанные ресурсы приложения/сборщик шифрования.
        # Настоящий modify_omni проходит GRE mapping и реальные shared chrome_hunks.
        with tempfile.TemporaryDirectory(prefix="altnet-thumbnail-test-") as temporary:
            root = Path(temporary)
            license_file = root / "ui/altnet-ui/node_modules/@noble/ciphers/LICENSE"
            license_file.parent.mkdir(parents=True)
            license_file.write_text("test license", encoding="utf-8")
            native = root / "browser/tor-browser/native"
            native.mkdir(parents=True)
            for name in ASSEMBLER["shared"]["MODULES"]:
                (native / name).write_text("// unrelated test resource\n", encoding="utf-8")
            dist = root / "dist"
            dist.mkdir()
            (dist / "index.html").write_text("<html><head></head></html>", encoding="utf-8")
            modify = ASSEMBLER["modify_omni"]
            raw = archive([(MEMBER, self.baseline), ("unrelated.bin", b"unchanged\0bytes")])
            with patch.dict(modify.__globals__, ROOT=root), \
                    patch.object(ASSEMBLER["subprocess"], "check_output", return_value=b"// cipher fixture\n"):
                output = modify(raw, False, dist, {})
            with zipfile.ZipFile(io.BytesIO(output)) as result:
                self.assertIsNone(result.testzip())
                self.assertEqual(result.read("unrelated.bin"), b"unchanged\0bytes")
                self.assertEqual(result.read(MEMBER), self.transform(self.baseline, SOURCE_PATH))
                self.assertEqual(result.namelist().count(MEMBER), 1)

    def test_eight_expiration_behavior_regressions(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "Для проверки нужен Node.js 22 или новее")
        patched = self.transform(self.baseline, SOURCE_PATH)
        data = {"source": expiration(patched.decode()).replace("export var ", "var ", 1),
                "baselineSource": expiration(self.baseline.decode()).replace("export var ", "var ", 1)}
        completed = subprocess.run([node, "--input-type=module", "-e", NODE_CHECKS],
                                   input=json.dumps(data), text=True, encoding="utf-8",
                                   capture_output=True, timeout=30)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        report = json.loads(completed.stdout)
        self.assertTrue(report["passed"])
        self.assertEqual(report["checks"], 8)
        self.assertTrue(report["baselineInvokesUnneededFilterAndWorker"])

    def test_full_original_archive_matches_live_candidate_when_supplied(self):
        if original_omni is None:
            self.skipTest("Полный исходный omni.ja отдельно задаётся через --original-omni")
        with zipfile.ZipFile(original_omni) as source:
            raw = source.read(MEMBER)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), ORIGINAL_SHA)
        self.assertEqual(expiration(raw.decode()), expiration(self.baseline.decode()))
        patched = self.transform(raw, SOURCE_PATH)
        self.assertEqual(hashlib.sha256(patched).hexdigest(), CANDIDATE_SHA)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--original-omni", type=Path)
    options, remaining = parser.parse_known_args()
    original_omni = options.original_omni
    unittest.main(argv=[sys.argv[0], *remaining])
