"""Собрать Linux-клиент из проверенной поставки Tor Browser 16.0.3 и сборки AltNet."""
import argparse
import copy
import hashlib
import io
from pathlib import Path, PurePosixPath
import re
import subprocess
import runpy
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
TOR_SHA256 = "b039d69954c941c3e36fb8139418acad9bc19c11018a9eb6cfcabb5a62fddabe"
shared = runpy.run_path(str(ROOT / "scripts/prepare-native-workspace-test.py"))


def linux_brand_assets(dist):
    icon_dir = "Browser/browser/chrome/icons/default/"
    content = "chrome/browser/content/branding/"
    shell, chrome = {}, {}
    with tarfile.open(ROOT / "browser/tor-browser/assets/altnet-icons.tar", "r") as icons:
        for size in (16, 32, 48, 64, 128, 256):
            name = f"default{size}.png"
            data = icons.extractfile(name).read()
            if size != 256:
                shell[icon_dir + name] = data
            chrome[content + f"icon{size}.png"] = data
        for name in ("about-logo.svg", "about-logo-small.svg", "about-logo.png", "about-logo@2x.png", "about-wordmark.svg"):
            chrome[content + name] = icons.extractfile("content/" + name).read()
    shell[icon_dir + "about-logo.svg"] = chrome[content + "about-logo.svg"]
    if (dist / "altnet-logo.png").read_bytes() != chrome[content + "icon256.png"]:
        raise ValueError("Значки интерфейса и нативного браузера различаются. Пересоберите ресурсы.")
    return shell, chrome


def modify_omni(raw, chrome, dist, brand):
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=2) as dst:
        names = src.namelist()
        if len(names) != len(set(names)):
            raise ValueError("Повторяющийся ресурс Firefox")
        if chrome and not set(brand).issubset(names):
            raise ValueError("Изменились пути значков браузера")
        if chrome and not set(shared["CHROME"]).issubset(names):
            raise ValueError("Неизвестная версия адресной строки")
        pages = shared["home_resources"](chrome)
        for name in names:
            data = pages[name] if name in pages else brand[name] if chrome and name in brand else src.read(name)
            if chrome and name in shared["CHROME"]:
                text = data.decode()
                for old, new in shared["chrome_hunks"](shared["CHROME"][name]):
                    if not old or text.count(old) != 1:
                        raise ValueError("Расхождение с исходным кодом браузера")
                    text = text.replace(old, new)
                data = text.encode()
            if name.endswith("/branding/brand.ftl"):
                data = re.sub(rb"(?m)^(-brand-(?:shorter|short|full|product)-name =) [^\r\n]+",rb"\1 AltNet Browser",data)
            dst.writestr(name, data)
        if not chrome:
            ui = ROOT / "ui/altnet-ui"
            opts = "require('esbuild').buildSync({stdin:{contents:require('fs').readFileSync(process.argv[1],'utf8'),resolveDir:process.cwd()},bundle:true,format:'esm',write:false,legalComments:'inline'}).outputFiles[0].contents"
            cipher = subprocess.check_output(["node","-e","process.stdout.write("+opts+")",str(ROOT / "browser/tor-browser/linux/workspace-cipher.mjs")],cwd=ui)
            dst.writestr("moz-src/browser/components/abouttor/LinuxWorkspaceCipher.sys.mjs", cipher)
            dst.writestr("moz-src/browser/components/abouttor/PasswordRotation.sys.mjs", shared["password_module"]())
            dst.write(ui / "node_modules/@noble/ciphers/LICENSE", "altnet-native/licenses/noble-ciphers.txt")
            for name in shared["MODULES"]:
                dst.write(ROOT / "browser/tor-browser/native" / name, "moz-src/browser/components/abouttor/" + name)
            if not (dist / "index.html").is_file():
                raise ValueError("Отсутствует собранный интерфейс AltNet")
            for path in sorted(dist.rglob("*")):
                if path.is_symlink():
                    raise ValueError("Ссылки в ресурсах клиента запрещены")
                if path.is_file():
                    rel = path.relative_to(dist).as_posix()
                    if not shared["bridge_native"]._ASSET.fullmatch(rel) or path.stat().st_size > shared["bridge_native"].ASSET_LIMIT:
                        raise ValueError("Недопустимый ресурс панели")
                    if rel == "index.html":
                        html = path.read_text(encoding="utf-8")
                        if html.count("<head>") != 1: raise ValueError("Неизвестный документ приложения")
                        dst.writestr(shared["PREFIX"] + rel, html.replace("<head>", '<head><meta name="altnet-native-storage" content="1">').encode())
                    else:
                        dst.write(path, shared["PREFIX"] + rel)
    return out.getvalue()


def add(out, name, data, mode):
    info = tarfile.TarInfo("altnet-browser/" + name)
    info.mode, info.size = mode, len(data)
    out.addfile(info, io.BytesIO(data))


def build(source, target, dist, transport_peers=None, bridge_seed=None, gpgv="gpgv", name_network=None):
    shell_icons, chrome_icons = linux_brand_assets(dist)
    with source.open("rb") as stream:
        digest = hashlib.sha256()
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(part)
        if digest.hexdigest() != TOR_SHA256:
            raise ValueError("SHA-256 не совпадает с проверенным подписанным архивом Tor Browser")
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r|xz") as old, tarfile.open(target, "w:gz", compresslevel=1) as out:
            seen = set()
            for entry in old:
                parts = PurePosixPath(entry.name).parts
                if not parts or parts[0] != "tor-browser" or ".." in parts:
                    raise ValueError("Недопустимый путь в архиве")
                rel = "/".join(parts[1:])
                if entry.islnk() or (entry.issym() and (entry.linkname.startswith("/") or ".." in PurePosixPath(entry.linkname).parts)):
                    raise ValueError("Неожиданная ссылка в архиве")
                info = copy.copy(entry)
                info.name = "altnet-browser" + ("/" + rel if rel else "")
                src = old.extractfile(entry) if entry.isfile() else None
                if rel in shell_icons:
                    icon = shell_icons.pop(rel)
                    info.size = len(icon)
                    src = io.BytesIO(icon)
                elif rel in ("Browser/omni.ja", "Browser/browser/omni.ja"):
                    data = modify_omni(src.read(), rel == "Browser/browser/omni.ja", dist, chrome_icons)
                    info.size = len(data)
                    src = io.BytesIO(data)
                    seen.add(rel)
                out.addfile(info, src)
            if shell_icons:
                raise ValueError("Отсутствуют значки нативного окна")
            if len(seen) != 2:
                raise ValueError("Отсутствуют ресурсы браузера")
            for name in ("altnet-meeting-catalog.service", "altnet-meeting-net.service", "altnet-meeting-router.service", "altnet-meeting.service"):
                add(out, "meeting/" + name, (ROOT / "systemd" / name).read_bytes().replace(b"\r\n", b"\n"), 0o644)
            add(out, "meeting/meeting-network.sh", (ROOT / "scripts/meeting-network.sh").read_bytes().replace(b"\r\n", b"\n"), 0o755)
            add(out, "Browser/altnet-linux/meeting-enrollment.py", (ROOT / "scripts/meeting-enrollment.py").read_bytes(), 0o644)
            linux = ROOT / "browser/tor-browser/linux"
            add(out,"Browser/defaults/pref/altnet-locale.js",b'pref("intl.locale.requested","ru");\n',0o644)
            if transport_peers is not None:
                import json
                entries=runpy.run_path(str(linux / "transport_peers.py"))["peers"](transport_peers)
                add(out, "network/transport-peers.json", json.dumps(entries).encode("ascii"), 0o644)
            # An invitation can supply the first public peer even on a seedless installation.
            add(out,"network/fast-ingress.py",(ROOT / "scripts/fast-ingress.py").read_bytes(),0o644)
            add(out,"network/install-fast-ingress.sh",(ROOT / "scripts/install-fast-ingress.sh").read_bytes().replace(b"\r\n",b"\n"),0o755)
            unit="altnet-fast-ingress.service"
            add(out,"network/"+unit,(ROOT / "systemd" / unit).read_bytes().replace(b"\r\n",b"\n"),0o644)
            add(out,"Browser/altnet-linux/invite_transport.py",(linux/"invite_transport.py").read_bytes(),0o644)
            add(out,"Browser/altnet-linux/onion_entry.py",(linux/"onion_entry.py").read_bytes(),0o644)
            for name in ("external_mail.py", "attachment_store.py", "keeper_client.py", "keeper_service.py", "document_cdr.py", "movie_encoder.py", "air_video.py", "air_motion.py", "air_tracks.py", "air_relay.py","air_live.py","air_capture.py", "anonymous_onion.py", "anonymous_air.py", "rnnoise/librnnoise.so", "rnnoise/COPYING"):
                add(out, "Browser/altnet-linux/" + name, (linux / name).read_bytes(), 0o644)
            add(out,"Browser/altnet-linux/air_tor.py",(linux/"air_tor.py").read_bytes(),0o644)
            add(out,"Browser/altnet-linux/onion_proxy.py",(linux/"onion_proxy.py").read_bytes(),0o644)
            add(out,"Browser/altnet-linux/bridge_tor.py",(ROOT/"scripts/bridge_tor.py").read_bytes(),0o644)
            for name in ("reputation_mailbox.py", "replica_car.py", "mailbox_bridge.py", "anonymous_personal_onion.py", "anonymous_reputation_transport.py",
                         "anonymous_tor_credentials.py", "anonymous_tor_session.py"):
                add(out,"Browser/altnet-linux/"+name,(linux/name).read_bytes(),0o644)
            for name in ("bridge_sources.py","tor-bridge-catalog.py","bridge_power.py","bridge_exchange.py","bridge_manager.py"):
                add(out,"Browser/altnet-linux/"+name,(ROOT/"scripts"/name).read_bytes(),0o644)
            keyring=ROOT/"browser/tor-browser/assets/tor-browser-developers.gpg"
            add(out,"Browser/altnet-linux/tor-browser-developers.gpg",keyring.read_bytes(),0o644)
            add(out,"Browser/altnet-linux/bridge_runtime.py",(linux/"bridge_runtime.py").read_bytes(),0o644)
            add(out,"Browser/altnet-linux/fast_replicas.py",(linux/"fast_replicas.py").read_bytes(),0o644)
            add(out,"Browser/altnet-linux/network_store.py",(linux/"network_store.py").read_bytes(),0o644)
            add(out,"network/altnet-bridges.service",(ROOT/"systemd/altnet-bridges.service").read_bytes().replace(b"\r\n",b"\n"),0o644)
            if bridge_seed:
                if not re.fullmatch(r"tor-expert-bundle-linux-x86_64-[0-9.]+\.tar\.gz",bridge_seed.name) or bridge_seed.stat().st_size>96<<20:
                    raise ValueError("Нужна подписанная поставка мостов Tor")
                signature=Path(str(bridge_seed)+".asc")
                verifier=runpy.run_path(str(ROOT/"scripts/tor-bridge-catalog.py"))
                verified=verifier["load_catalog"](bridge_seed,signature,keyring,gpgv)
                bundle=bridge_seed.read_bytes()
                if hashlib.sha256(bundle).hexdigest()!=verified["sha256"]: raise ValueError("Поставка изменилась")
                prefix="Browser/altnet-linux/bridge-seed/"+bridge_seed.name
                add(out,prefix,bundle,0o644)
                add(out,prefix+".asc",signature.read_bytes(),0o644)
            add(out,"Browser/altnet-linux/entry_control.py",(linux/"entry_control.py").read_bytes(),0o644)
            for name in ("network_names.py", "name_witness.py"):
                add(out, "Browser/altnet-linux/"+name, (linux/name).read_bytes(), 0o644)
            if name_network is not None:
                # Только согласованный публичный состав выпуска. Ключей подписания в пакете нет.
                names = runpy.run_path(str(linux/"network_names.py"))
                raw = name_network.read_bytes()
                names["client_network"](names["read_config"](raw))
                add(out, "Browser/altnet-linux/name-network.json", raw, 0o644)
            add(out,"Browser/altnet-linux/check_transport.py",(linux/"check_transport.py").read_bytes(),0o644)
            for unit in ("altnet-onion-entry.service","altnet-entry-control.socket","altnet-entry-control@.service","altnet-air-tor.socket","altnet-air-tor@.service"):
                add(out,"network/"+unit,(ROOT/"systemd"/unit).read_bytes().replace(b"\r\n",b"\n"),0o644)
            add(out,"altnet-logo.png",(dist / "altnet-logo.png").read_bytes(),0o644)
            for name in ("altnet-browser", "altnet-browser.desktop", "start-console"):
                add(out, name, (linux / name).read_bytes().replace(b"\r\n", b"\n"), 0o644 if name.endswith(".desktop") else 0o755)
            for name in ("site_transport.py", "voice_transport.py", "contact_air.py", "contact_sync.py", "join_link.py", "open_address.py", "transport_peers.py", "meeting_directory.py", "meeting_catalog.py", "site_mesh.py", "site_onion.py", "bridge_route.py"):
                path = linux / name if name in ("site_transport.py", "voice_transport.py", "contact_air.py", "contact_sync.py", "join_link.py", "open_address.py", "transport_peers.py", "meeting_directory.py", "meeting_catalog.py") else ROOT / "scripts" / name
                add(out, "Browser/altnet-linux/" + name, path.read_bytes(), 0o644)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--dist", type=Path, default=ROOT / "ui/altnet-ui/dist")
    ap.add_argument("--transport-peers", type=Path, help="JSON со входными TLS-пирами дистрибутива и закреплёнными ключами Yggdrasil")
    ap.add_argument("--bridge-seed",type=Path,help="Подписанный Linux Tor Expert Bundle и .asc рядом для первого автономного запуска")
    ap.add_argument("--name-network", type=Path, help="Согласованный публичный состав сети имён для всех клиентов выпуска")
    ap.add_argument("--gpgv",default="gpgv")
    args = ap.parse_args()
    with tempfile.NamedTemporaryFile(dir=args.output.parent, delete=False) as tmp:
        stage = Path(tmp.name)
    try:
        build(args.source, stage, args.dist, args.transport_peers,args.bridge_seed,args.gpgv,args.name_network)
        stage.replace(args.output)
    finally:
        stage.unlink(missing_ok=True)
