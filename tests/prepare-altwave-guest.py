"""Bundle the isolated Ubuntu AltWave QA harness, never an installer."""
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile

here = Path(__file__).resolve().parent
repo = here.parent
ui = repo / "ui/altnet-ui"
native = repo / "browser/tor-browser/native"
sys.path.insert(0, str(repo / "scripts"))
shared = runpy.run_path(str(repo / "scripts/prepare-native-workspace-test.py"))
modules = {name:(native / name).read_bytes() for name in shared["MODULES"]}
modules["PasswordRotation.sys.mjs"] = shared["password_module"]()
modules["LinuxWorkspaceCipher.sys.mjs"] = subprocess.check_output([
    "node","-e","""process.stdout.write(require('esbuild').buildSync({
        stdin:{contents:require('fs').readFileSync('../../browser/tor-browser/linux/workspace-cipher.mjs','utf8'),
        resolveDir:process.cwd()},bundle:true,format:'esm',write:false,legalComments:'inline'}).outputFiles[0].contents)"""
],cwd=ui)
program = r"""
import {build} from "vite";
import {execFileSync} from "node:child_process";
const [song]=JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--song"],{windowsHide:true}));
const bundle=await build({publicDir:false,logLevel:"error",plugins:[{
  name:"isolated-altwave-source",enforce:"pre",
  transform(code,id){
    if(id.endsWith("tests/native-altwave.jsx"))return code.replace("__SONG__",song);
    if(id.endsWith("core/sites/movieLibrary.ts"))return code.replaceAll("workspaceRecords()","window.qaAudio");
  }
}],build:{write:false,rollupOptions:{input:"tests/native-altwave.jsx",output:{inlineDynamicImports:true}}}});
const js=bundle.output.find(f=>f.type==="chunk"&&f.isEntry);
if(!js||!js.code.includes("qaAudio")||js.code.includes("__SONG__"))throw Error("Test entry unavailable");
process.stdout.write(js.code);
"""
fixture = subprocess.check_output(["node","--input-type=module","-e",program],cwd=ui)
with tarfile.open(sys.argv[1],"x:gz") as archive:
    for name in ("ubuntu-workspace.py","ubuntu-password-driver.py","tor-native-ui.py","ubuntu-altwave-guest.py"):
        archive.add(here/name,arcname=name)
    for name, data in {**modules,"modules.json":json.dumps(list(modules)).encode(),"test.js":fixture}.items():
        info = tarfile.TarInfo(name)
        info.size = len(data)
        archive.addfile(info,io.BytesIO(data))
