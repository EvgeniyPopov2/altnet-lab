"""Only for an isolated AltNet install and a local Ubuntu test VM.

Windows release for messages and ringing. Capture is only ever requested in
the Go virtual-device test binary. Do not print invitation material or PCM.
"""
import argparse
import base64
import hashlib
import io
import secrets
import contextlib
import json
import math
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import tempfile
import threading
import time

import paramiko


PULSE = "export XDG_RUNTIME_DIR=/run/user/$(id -u); "
CLIENT = "exec /opt/altnet-browser/altnet-setup desktop-air"


def require(ok, label):
    if not ok:
        raise RuntimeError(label)


def run(ssh, command):
    _, stdout, _ = ssh.exec_command(command, timeout=30)
    text = stdout.read().decode().strip()
    require(stdout.channel.recv_exit_status() == 0, "Ubuntu command failed")
    return text


@contextlib.contextmanager
def bridge(ssh):
    # Forward only the guest's loopback Yggdrasil entry. No port for
    # messages or media is forwarded, these use the real IPv6 overlay.
    uri = run(ssh, "cat /run/yggdrasil/altnet-loopback.uri")
    require(re.fullmatch(r"tls://127\.0\.0\.1:17910\?key=[0-9a-f]{64}", uri), "VM entry")
    require(not run(ssh, "test ! -s /etc/altnet-transport/invite-peers.json || echo external"),
            "use an isolated VM without external entry peers")
    addr = ("127.0.0.1", 17910)

    def pump(src, dst):
        try:
            while data := src.recv(65536):
                dst.sendall(data)
        except (OSError, EOFError):
            pass
        finally:
            src.close()
            dst.close()

    with socket.socket() as sock:
        sock.bind(addr)
        sock.listen(2)

        def listen():
            while True:
                try:
                    local, source = sock.accept()
                except OSError:
                    return
                remote = ssh.get_transport().open_channel("direct-tcpip", addr, source, timeout=8)
                for args in [(local, remote), (remote, local)]:
                    threading.Thread(target=pump, args=args, daemon=True).start()

        threading.Thread(target=listen, daemon=True).start()
        yield uri


class Side:
    def __init__(self, inp, out, _):
        self.inp, self.out, self.events = inp, out, []

    def ask(self, op="poll", value=""):
        self.inp.write((json.dumps(dict(op=op, value=value)) + "\n").encode())
        self.inp.flush()
        for event in json.loads(self.out.readline()):
            require(event["op"] not in ("deviceError", "closed"), "unexpected closure")
            self.events.append(event)

    def take(self, op):
        until = time.monotonic() + 26
        while time.monotonic() < until:
            for i, ev in enumerate(self.events):
                if ev["op"] == op:
                    return self.events.pop(i)
            time.sleep(.15)
            self.ask()
        raise TimeoutError(op)


@contextlib.contextmanager
def session(ssh, uri, binary, audio=False, video_host=None):
    with tempfile.TemporaryDirectory() as tmp:
        args = [binary, "desktop-air"]
        environment = dict(os.environ, TEMP=tmp, TMP=tmp)
        cmd = ""
        if audio:
            # Only the test target accepts these flags. Never invoke
            # desktop-air with physical Windows devices for duplex audio.
            args = [binary, "-test.run=^TestDesktopAirLive$", "-test.timeout=90s"]
            environment["ALTNET_TEST_VIRTUAL_AUDIO"] = "1"
            cmd = PULSE + "export PULSE_SOURCE=alt_tx.monitor PULSE_SINK=alt_rx; "
        with subprocess.Popen(args, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:
            limit = threading.Timer(100, proc.kill)
            limit.start()
            if video_host:
                cmd += "export ALTNET_TEST_VIRTUAL_VIDEO=1; "
                cmd += "exec " + video_host + " -test.run=^TestDesktopAirVirtualHost$ -test.timeout=90s"
            else:
                cmd += CLIENT
            a = Side(*ssh.exec_command(cmd, timeout=45))
            b = Side(proc.stdin, proc.stdout, None)
            try:
                a.ask("host")
                link = a.take("link")["value"]
                a.take("local")
                require(link.startswith("alt://air/v1/"), "bad invite")
                # Verify this is the local fixture before invoking the guest.
                token = link.split("/")[-1]
                env = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
                require(json.loads(base64.b64decode(env["Body"]))["Entry"] == uri, "wrong entry")
                start = time.monotonic()
                b.ask("join", link)
                code = b.take("verify")["value"]
                require(code == a.take("verify")["value"], "mismatched confirmation")
                for side in a, b:
                    side.ask("confirm", code)
                for side in a, b:
                    side.take("connected")
                print("Verified connection in %.2fs" % (time.monotonic() - start))
                yield a, b, Path(tmp)
            finally:
                try:
                    a.inp.close()
                    proc.stdin.close()
                    proc.wait(12)
                finally:
                    limit.cancel()
                    if proc.poll() is None:
                        proc.kill()
            require(proc.returncode == 0, "Windows process failed")


def chat(ssh, uri, binary):
    with session(ssh, uri, binary) as (a, b, _):
        for i in range(5):
            for src, dst, label in [(a, b, "Ubuntu"), (b, a, "Windows")]:
                line = f"{label} Тест №{i+1} ✅"
                src.ask("text", line)
                require(dst.take("text")["value"] == line, "wrong text")
                require(src.take("ack")["id"] == i + 1, "wrong ACK")
        for sender, receiver in [(a, b), (b, a)]:
            sender.ask("call")
            receiver.take("call")
            receiver.ask("end")
            sender.take("end")
        print("10 messages and ACKs, two ring and decline paths")


def measure(name, data, expected, other):
    def tone(freq):
        wave = [math.sin(2*math.pi*freq*i/16000) for i in range(320)]
        quad = [math.cos(2*math.pi*freq*i/16000) for i in range(320)]
        for k in range(0, len(data) - 639, 640):
            frame = struct.unpack_from("<320h", data, k)
            yield math.hypot(sum(x*z for x, z in zip(frame, wave)),
                             sum(x*z for x, z in zip(frame, quad))) / 160
    hits = [i for i, n in enumerate(tone(expected)) if n > 1000]
    wrong = sum(n > 1000 for n in tone(other))
    require(len(hits) >= 280 and wrong == 0, "missing or echoed tone")
    gap = max((b-a-1)*20 for a, b in zip(hits, hits[1:]))
    print(name, len(hits), "frames, max internal gap", gap, "ms")
    require(gap <= 100, "long audio gap")


@contextlib.contextmanager
def video_peer(ssh, binary):
    if not binary:
        yield None
        return
    # На ВМ копируем только тестовую программу без конфигурации и ключей.
    path = "/tmp/altnet-check-" + secrets.token_hex(16)
    with ssh.open_sftp() as sftp:
        with sftp.open(path, "wx") as f:
            f.set_pipelined(True)
            f.write(binary.read_bytes())
        try:
            require(run(ssh, "sha256sum " + path).split()[0] == hashlib.sha256(binary.read_bytes()).hexdigest(),
                    "test binary mismatch")
            sftp.chmod(path, 0o700)
            yield path
        finally:
            sftp.remove(path)


def pictures(a, b):
    from PIL import Image
    counts = [0, 0]
    distinct = [set(), set()]
    for side in a, b:
        side.take("videoReady")
        side.ask("videoOn")
    start = time.monotonic()
    while time.monotonic() - start < 7:
        for i, side in enumerate((a, b)):
            side.ask()
            for item in side.events:
                require(item["op"] not in ("cameraError", "end"), "camera stopped")
                if item["op"] != "remoteFrame":
                    continue
                raw = base64.b64decode(item["value"].split(",", 1)[1], validate=True)
                with Image.open(io.BytesIO(raw)) as image:
                    require(image.size == (480, 270), "unexpected resolution")
                    red, green, blue = image.convert("RGB").getpixel((8, 8))
                    require(red > blue + 90 if i == 0 else blue > red + 90, "wrong direction")
                counts[i] += 1
                distinct[i].add(hashlib.sha256(raw).digest())
            side.events.clear()
        time.sleep(.025)
    for i, direction in enumerate(("Windows to Ubuntu", "Ubuntu to Windows")):
        print(direction, counts[i], "decoded frames,", len(distinct[i]), "different images")
        require(counts[i] >= 26 and len(distinct[i]) >= 18, "video stalled")
    for src, dst in [(a, b), (b, a)]:
        src.ask("videoOff")
        dst.take("remoteOff")
    a.ask("text", "Проверка после выключения камер")
    require(b.take("text")["value"] == "Проверка после выключения камер", "session ended")
    a.take("ack")


def duplex(ssh, uri, binary, video_host=None):
    run(ssh, PULSE + "pulseaudio --check || pulseaudio --start --exit-idle-time=900")
    ids = []
    try:
        for label in ("alt_tx", "alt_rx"):
            key = run(ssh, PULSE + "pactl load-module module-null-sink sink_name=" + label +
                      " rate=16000 channels=1")
            require(key.isdigit(), "audio module")
            ids.append(key)
        with session(ssh, uri, binary, audio=True, video_host=video_host) as (a, b, folder):
            opts = " --raw --rate=16000 --channels=1 --format=s16le --latency-msec=40"
            rx = ssh.exec_command(PULSE + "timeout 14 parec --device=alt_rx.monitor" + opts, timeout=25)
            tx = ssh.exec_command(PULSE + "timeout 14 ffmpeg -nostdin -loglevel error -re -f lavfi "
                                 "-i sine=frequency=850:sample_rate=16000:duration=12 -f s16le - | "
                                 "pacat --device=alt_tx" + opts, timeout=25)
            b.ask("call")
            a.take("call")
            a.ask("call")
            a.take("talking")
            b.take("talking")
            if video_host:
                pictures(a, b)
            else:
                until = time.monotonic() + 7
                while time.monotonic() < until:
                    for side in a, b:
                        side.ask()
                    time.sleep(.25)
            b.ask("end")
            a.take("end")
            received = (folder / "received-test.pcm").read_bytes()
        measure("Windows to Ubuntu", rx[1].read(), 550, 850)
        measure("Ubuntu to Windows", received, 850, 550)
        require(tx[1].channel.recv_exit_status() == 0, "tone generator")
    finally:
        for key in ids:
            run(ssh, PULSE + "pactl unload-module " + key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--known-hosts", required=True)
    parser.add_argument("--qa", type=Path, required=True)
    parser.add_argument("--audio-test-exe", type=Path)
    parser.add_argument("--linux-video-test", type=Path)
    args = parser.parse_args()
    require(not args.linux_video_test or args.audio_test_exe, "video requires two test programs")
    require(os.name == "nt" and args.qa.resolve() != Path(os.environ["LOCALAPPDATA"]).resolve(),
            "use a dedicated staging install")
    os.environ["LOCALAPPDATA"] = str(args.qa.resolve())
    root = args.qa.resolve() / "AltNet/Desktop"
    win = root / "app/AltNet.exe"
    identity = root / "data/fast-node.dpapi"
    initial = identity.read_bytes() if identity.exists() else None
    with paramiko.SSHClient() as ssh:
        ssh.load_host_keys(args.known_hosts)
        ssh.connect("127.0.0.1", port=args.port, username=args.user, key_filename=args.key,
                    allow_agent=False, look_for_keys=False, timeout=10, banner_timeout=25)
        with bridge(ssh) as uri:
            chat(ssh, uri, win)
            after = identity.read_bytes()
            require(initial is None or after == initial, "changed identity")
            chat(ssh, uri, win)
            require(identity.read_bytes() == after, "changed identity at restart")
            if args.audio_test_exe:
                with video_peer(ssh, args.linux_video_test) as video:
                    duplex(ssh, uri, args.audio_test_exe.resolve(), video)


if __name__ == "__main__":
    main()
