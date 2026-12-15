"""Две обычные загрузки одного изолированного профиля Gecko с корректным завершением между ними."""
import argparse
import os
from pathlib import Path
import runpy
import shutil
import socket
import subprocess
import tempfile
import uuid

native = runpy.run_path(str(Path(__file__).with_name("tor-native-ui.py")))
Client, receive, wait = (native[name] for name in ("Client", "receive", "wait_for"))


def launch(browser, root, port, value, seed):
    profile = root / "profile"
    env = {**os.environ, "APPDATA": str(root / "appdata"), "LOCALAPPDATA": str(root / "localappdata"),
           "MOZ_DISABLE_NONLOCAL_CONNECTIONS": "1", "TOR_SKIP_LAUNCH": "1", "TOR_SKIP_CONTROLPORTTEST": "1"}
    args = [str(browser), "-no-remote", "-profile", str(profile), "-headless", "-marionette",
            "--remote-allow-system-access", "about:altnet"]
    with (root / "firefox.log").open("ab") as log:
        proc = subprocess.Popen(args, env=env, stdout=log, stderr=log)
        try:
            def connect():
                if proc.poll() is not None:
                    raise RuntimeError("Браузер завершился до проверки")
                try:
                    return socket.create_connection(("127.0.0.1", port), 1)
                except OSError:
                    return None
            with wait(connect, "Gecko startup", timeout=60) as sock:
                sock.settimeout(30)
                receive(sock)
                client = Client(sock)
                client.call("WebDriver:NewSession", {"capabilities": {}})
                client.call("Marionette:SetContext", {"value": "chrome"})
                def script(code, *args):
                    return client.call("WebDriver:ExecuteScript", {"script": code, "args": list(args)})["value"]
                prefix = "let w=Services.wm.getMostRecentWindow('navigator:browser'),b=w.gBrowserInit.altNetWorkspace?.client;"
                wait(lambda: script(prefix + "return b?.contentTitle === 'AltNet';"), "startup panel")
                addon = script("""const {AddonManager}=ChromeUtils.importESModule("resource://gre/modules/AddonManager.sys.mjs");
                return AddonManager.getAddonByID("{73a6fe31-595d-460b-a920-fcc0f8843232}").then(a=>!!a?.isActive);""")
                owner = script(prefix + """
                  const [seed, value] = arguments;
                  const principal=Services.scriptSecurityManager.createContentPrincipal(Services.io.newURI('resource://altnet-client-data/'),{});
                  let out={};try{
                    const storage=Services.domStorageManager.createStorage(null,principal,principal,'resource://altnet-client-data/',false);
                    if(seed)storage.setItem('probe',value);out.ls=storage.getItem('probe')===value;
                  }catch(e){out.lsError=e.name}
                  return (async()=>{try{
                    const db=await new Promise((resolve,reject)=>{let r=w.indexedDB.openForPrincipal(principal,'test',1);
                      r.onupgradeneeded=()=>r.result.createObjectStore('values');r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error)});
                    out.idb=await new Promise((resolve,reject)=>{const tx=db.transaction('values',seed?'readwrite':'readonly');let st=tx.objectStore('values');
                      if(seed)st.put(value,'probe');let r=st.get('probe');tx.oncomplete=()=>resolve(r.result===value);tx.onabort=()=>reject(tx.error)});
                    db.close();
                  }catch(e){out.idbError=e.name}return out})();""",seed,value)
                print("Хранилище владельца окна:",owner,flush=True)
                # Строка и двоичная запись существуют только в профиле теста.
                result = script(prefix + """
                const [seed, value]=arguments;
                let expr=async function(seed, value) {
                  if(seed) content.localStorage.setItem('altnet.persistence.probe',value);
                  const local=content.localStorage.getItem('altnet.persistence.probe');
                  const db=await new Promise((resolve,reject)=>{let r=content.indexedDB.open('synthetic-persistence',1);
                    r.onupgradeneeded=()=>r.result.createObjectStore('test');r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error)});
                  const idb=await new Promise((resolve,reject)=>{let tx=db.transaction('test',seed?'readwrite':'readonly'),store=tx.objectStore('test');
                    if(seed)store.put(value,'v');let r=store.get('v');tx.oncomplete=()=>resolve(r.result||null);tx.onabort=()=>reject(tx.error)});
                  db.close();return {local,idb};
                };
                let mm=b.messageManager;return new Promise(resolve=>{mm.addMessageListener('altnet:restart-test',function f(msg){
                  mm.removeMessageListener('altnet:restart-test',f);resolve(msg.data)});
                  let code='('+expr+')('+JSON.stringify(seed)+','+JSON.stringify(value)+').then(x=>sendAsyncMessage("altnet:restart-test",x),()=>sendAsyncMessage("altnet:restart-test",{}))';
                  mm.loadFrameScript('data:application/javascript,'+encodeURIComponent(code),false)});
                """, seed, value)
                print("Первый запуск" if seed else "Повторный запуск", "NoScript:", addon,
                      "localStorage:", result.get("local") == value, "IndexedDB:", result.get("idb") == value, flush=True)
                try:
                    client.call("Marionette:Quit", {"flags": ["eAttemptQuit"]})
                except (OSError, RuntimeError):
                    pass
            proc.wait(timeout=35)
            return result.get("local") == value and result.get("idb") == value, addon
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--browser", required=True, type=Path)
    ap.add_argument("--factory-profile", required=True, type=Path, help="Только чистый шаблон из архива сборки")
    args = ap.parse_args()
    root = Path(tempfile.mkdtemp(prefix="altnet-restart-", dir=os.environ["TEMP"]))
    print("Изолированный профиль:", root, flush=True)
    profile = root / "profile"
    profile.mkdir()
    noscript = "{73a6fe31-595d-460b-a920-fcc0f8843232}.xpi"
    (profile / "extensions").mkdir()
    shutil.copyfile(args.factory_profile / "extensions" / noscript, profile / "extensions" / noscript)
    for part in ("appdata", "localappdata"):
        (root / part).mkdir()
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
    (profile / "user.js").write_text(f'user_pref("marionette.port",{port});\n'
        'user_pref("network.proxy.type",1);\nuser_pref("network.proxy.socks","127.0.0.1");\n'
        'user_pref("network.proxy.socks_port",1);\nuser_pref("network.proxy.socks_remote_dns",true);\n'
        'user_pref("privacy.spoof_english",2);\n',encoding="utf-8")
    marker = str(uuid.uuid4())
    first = launch(args.browser, root, port, marker, True)
    second = launch(args.browser, root, port, marker, False)
    if first != (True, True) or second != (True, True):
        raise SystemExit("Сохранность данных панели и активный NoScript не подтверждены")
    print("PASS: данные панели пережили завершение Gecko, NoScript активен в обоих запусках")

