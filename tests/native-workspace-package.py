#!/usr/bin/env python3
"""Only synthetic files in a fresh temporary directory on H:."""
import os
import runpy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/prepare-native-workspace-test.py"


class BundledWorkspacePackageTests(unittest.TestCase):
    def test_test_copy_preserves_source_and_excludes_user_profile(self):
        with tempfile.TemporaryDirectory(prefix="altnet-package-test-", dir=os.environ.get("TEMP")) as tmp:
            root = Path(tmp); browser = root / "original" / "Browser"; browser.mkdir(parents=True)
            (browser / "firefox.exe").write_bytes(b"synthetic executable")
            archive = browser / "omni.ja"
            with zipfile.ZipFile(archive, "w") as out:
                for name in ("NativeWorkspaceShell.sys.mjs", "NativeSessionChannel.sys.mjs"):
                    out.writestr("moz-src/browser/components/abouttor/" + name, b"old synthetic module")
            sys.path.insert(0, str(SCRIPT.parent))
            self.addCleanup(sys.path.remove, str(SCRIPT.parent))
            pack = runpy.run_path(str(SCRIPT))
            (browser / "browser").mkdir()
            chrome = browser / "browser/omni.ja"
            with zipfile.ZipFile(chrome, "w") as out:
                for entry, path in pack["CHROME"].items():
                    out.writestr(entry, "\n".join(old for old, _ in pack["chrome_hunks"](path)))
            original_chrome = chrome.read_bytes()
            original = archive.read_bytes()
            private = browser / "TorBrowser/Data/Browser/profile.default/private.txt"
            private.parent.mkdir(parents=True); private.write_text("synthetic private data", encoding="utf-8")
            dist = root / "dist"; (dist / "assets").mkdir(parents=True)
            (dist / "index.html").write_text("<title>synthetic</title>", encoding="utf-8")
            (dist / "assets/app-test.js").write_text("synthetic", encoding="utf-8")
            work = root / "work"; work.mkdir()
            command = [sys.executable, "-B", str(SCRIPT), "--browser", str(browser / "firefox.exe"), "--dist", str(dist), "--temp", str(work)]
            env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
            result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", env=env, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            copies = list(work.glob("altnet-bundled-workspace-*")); self.assertEqual(len(copies), 1)
            copy = copies[0] / "Browser"
            self.assertFalse((copy / "TorBrowser/Data").exists())
            self.assertEqual(private.read_text(encoding="utf-8"), "synthetic private data")
            self.assertEqual(archive.read_bytes(), original)
            self.assertEqual(chrome.read_bytes(), original_chrome)
            with zipfile.ZipFile(copy / "browser/omni.ja") as updated:
                for entry, path in pack["CHROME"].items():
                    for _, after in pack["chrome_hunks"](path):
                        self.assertIn(after, updated.read(entry).decode())
            with zipfile.ZipFile(copy / "omni.ja") as bundled:
                password=pack["password_module"]()
                self.assertIn(b"rotateStoredPassword",password)
                self.assertEqual(bundled.read("moz-src/browser/components/abouttor/PasswordRotation.sys.mjs"),password)
                self.assertFalse(any(name.startswith("altnet-workspace-client/") and "PasswordRotation" in name for name in bundled.namelist()))
                self.assertEqual(bundled.read("altnet-workspace-client/index.html"), b"<title>synthetic</title>")
                self.assertEqual(bundled.read("altnet-workspace-client/assets/app-test.js"), b"synthetic")
                for name in pack["MODULES"]:
                    self.assertEqual(bundled.read("moz-src/browser/components/abouttor/" + name), (ROOT / "browser/tor-browser/native" / name).read_bytes())

    def test_chrome_voice_sources_match_the_source_build_patch(self):
        patch = (ROOT / "browser/tor-browser/patches/0001-about-altnet.patch").read_text(encoding="utf-8")
        for name in ("WorkspaceRecords.sys.mjs", "WorkspaceRecordsFrame.js", "VoiceSession.sys.mjs",
                     "NativeWorkspaceShell.sys.mjs", "ContactPreviewFrame.js", "AccountRecordsFrame.js"):
            path = "browser/components/abouttor/" + name
            block = patch.split(f"diff --git a/{path} b/{path}\n", 1)[1].split("\ndiff --git ", 1)[0]
            source = "\n".join(line[1:] for line in block.splitlines() if line.startswith("+") and not line.startswith("+++")) + "\n"
            self.assertEqual(source, (ROOT / "browser/tor-browser/native" / name).read_text(encoding="utf-8"))
            self.assertIn(f'+    "{name}",', patch)

    def test_short_mail_name_native_confirmation(self):
        # Same TypeScript imports and dispatcher as the privileged editing module.
        program = r"""
          import {strict as assert} from 'node:assert';
          import {describeEdit,performEdit} from '../../browser/tor-browser/native/AccountEdit.mjs';
          for (const profile of ['anon','fast']) {
            const action={op:'mailName',profile,name:'evgeniy'};
            const check=obj=>describeEdit(JSON.stringify(obj),profile);
            const q=await check(action);
            assert(q.vaultOnly && q.description.includes("evgeniy@mail.alt"));
            const changed=[];
            await performEdit({setMailName:async(...a)=>changed.push(a)},q);
            assert.deepEqual(changed,[[profile,"evgeniy"]]);
            assert((await check({...action,name:""})).vaultOnly);
            await assert.rejects(check({...action,profile:profile==="anon"?"fast":"anon"}));
            await assert.rejects(check({...action,owner:"1".repeat(64)}));
            for(const name of ["EVGENIY","\u0435vgeniy","test@mail.alt","bad\nname","jo","a".repeat(33),null])
              await assert.rejects(check({...action,name}));
          }
        """
        cwd = ROOT / "ui/altnet-ui"
        source = subprocess.check_output(["node", "-e", """
            const options={stdin:{contents:require('fs').readFileSync(0,'utf8'),resolveDir:process.cwd()},
              platform:'node',bundle:true,format:'esm',write:false,nodePaths:[process.cwd()+'/node_modules']};
            process.stdout.write(require('esbuild').buildSync(options).outputFiles[0].contents);
        """], cwd=cwd, input=program.encode(), timeout=30)
        subprocess.run(["node", "--input-type=module", "-"], cwd=cwd, input=source, check=True, timeout=30)

    def test_workspace_exposes_only_internal_mail(self):
        handler = (ROOT / "browser/tor-browser/native/WorkspaceRecords.sys.mjs").read_text(encoding="utf-8")
        branch = handler.split('role === "panel" && bucket === "external-mail") {', 1)[1].split('}', 1)[0].strip()
        self.assertEqual(branch, 'throw Error("Internal mail only");')
        self.assertNotIn("await externalMail(", handler)

    def test_unknown_assets_are_rejected_before_copy(self):
        with tempfile.TemporaryDirectory(prefix="altnet-package-test-", dir=os.environ.get("TEMP")) as tmp:
            root = Path(tmp); browser = root / "Browser"; browser.mkdir()
            (browser / "firefox.exe").write_bytes(b"test"); (browser / "omni.ja").write_bytes(b"test")
            dist = root / "dist"; dist.mkdir(); (dist / "index.html").write_text("test"); (dist / "private.json").write_text("test")
            work = root / "work"; work.mkdir()
            result = subprocess.run([sys.executable, "-B", str(SCRIPT), "--browser", str(browser / "firefox.exe"),
                                     "--dist", str(dist), "--temp", str(work)], capture_output=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(list(work.iterdir()), [])
            self.assertEqual((browser / "omni.ja").read_bytes(), b"test")


if __name__ == "__main__":
    unittest.main()
