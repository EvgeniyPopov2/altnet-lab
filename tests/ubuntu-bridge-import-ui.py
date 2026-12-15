"""Живая проверка диалога импорта в Ubuntu. Требуются Xvfb, xdotool, openbox и sudo."""
import os
from pathlib import Path
import pwd
import runpy
import subprocess
import sys
import tempfile
import time

media = runpy.run_path(str(Path(__file__).with_name("ubuntu-voice-room.py")))
workspace = media["workspace"]


def check(root, installation):
    home = Path.home()
    config = home/".local/share/altnet/bridge-client"
    config.mkdir(parents=True)
    (config/"enabled").touch()
    installed = installation/"Browser/altnet-linux"
    archive = next((installed/"bridge-seed").glob("*.tar.gz"))
    bad = root/"invalid.tar.gz"
    bad.write_bytes(b"invalid")
    Path(str(bad)+".asc").write_bytes(b"invalid")
    socks = Path("/run/user")/str(os.getuid())/"altnet-bridges/socks"
    with open(root/"runtime.log","wb") as log:
        wm = subprocess.Popen(["openbox"],stdout=log,stderr=log)
        daemon = subprocess.Popen([sys.executable,"-IB",str(installed/"bridge_runtime.py"),"serve"],stdout=log,stderr=log)
        try:
            workspace["wait"](lambda:socks.is_socket(),"служба мостов",30)
            with workspace["session"](root,executable=installation/"altnet-browser",headless=False,
                                      require_tor_status=False,expected_socket=socks) as browser:
                browser.panel("win.document.querySelector('button[title=\"Закрыть все\"]')?.click();return true;")
                media["tap"](browser,"button","Мосты Tor")
                for path,expected in ((bad,"Импорт не завершён"),(archive,"Подпись Tor Project проверена")):
                    media["tap"](browser,"button","Импортировать каталог из файлов")
                    def picker():
                        name=subprocess.run(["xdotool","getactivewindow","getwindowname"],capture_output=True,text=True)
                        return "Tor Expert Bundle" in name.stdout
                    workspace["wait"](picker,"системный выбор файла",15)
                    subprocess.run(["xdotool","key","ctrl+l"],check=True)
                    time.sleep(.2)
                    subprocess.run(["xdotool","type",str(path)],check=True)
                    subprocess.run(["xdotool","key","Return"],check=True)
                    time.sleep(1)
                    if picker():
                        subprocess.run(["xdotool","key","Return"],check=True)
                    workspace["wait"](lambda:not picker(),"закрытие окна выбора архива",12)
                    workspace["wait"](lambda:browser.panel("return win.document.body.innerText.includes(args[0]);",expected),expected,35)
                print("PASS: системный диалог Ubuntu, отказ при неверной подписи, подтверждение подписанного каталога",flush=True)
        finally:
            daemon.terminate()
            daemon.wait(timeout=30)
            wm.terminate()
            wm.wait(timeout=10)


if __name__=="__main__":
    if len(sys.argv)==4 and sys.argv[1]=="--inside":
        check(Path(sys.argv[2]),Path(sys.argv[3]))
    else:
        installation=Path(sys.argv[1]).resolve()
        with tempfile.TemporaryDirectory(prefix="altnet-bridge-ui-") as tmp:
            root=Path(tmp)
            for name in ("home","runtime"):
                (root/name).mkdir(mode=0o700)
            script='''set -eu
mount --bind "$1/runtime" "/run/user/$2"
exec runuser -u "$3" -- env HOME="$1/home" XDG_RUNTIME_DIR="/run/user/$2" GTK_USE_PORTAL=0 dbus-run-session -- xvfb-run -a -s "-screen 0 1440x1000x24" /usr/bin/python3 -IB "$4" --inside "$1" "$5"
'''
            subprocess.run(["sudo","-n","unshare","--mount","--propagation","private","sh","-c",script,
                            "qa",tmp,str(os.getuid()),pwd.getpwuid(os.getuid()).pw_name,
                            str(Path(__file__).resolve()),str(installation)],check=True)
