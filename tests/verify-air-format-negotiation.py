"""Проверка принятой HD-дорожки и её отзыва между двумя Ubuntu-клиентами."""
import argparse
import base64
from contextlib import ExitStack
import json
from pathlib import Path
import runpy
import secrets
import time
import tempfile
import wave

room = runpy.run_path(str(Path(__file__).with_name("verify-contact-air.py")))
mesh = room["mesh"]


def observe(endpoint, accepts):
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        state = endpoint.cmd("hd_view")
        if accepts(state):
            return state
        time.sleep(.25)
    raise AssertionError((endpoint.name, state))


def verify(config, *, installed=None, preview=None):
    endpoint = mesh["Endpoint"]
    if installed:
        native = runpy.run_path(str(Path(__file__).with_name("device-sync-stage.py")))
        files = {k:Path(__file__).with_name(k).read_bytes() for k in (
            "ubuntu-workspace.py", "ubuntu-password-driver.py", "tor-native-ui.py",
            "ubuntu-identity-guest.py", "ubuntu-voice-room.py")}

        class InstalledClient(native["DeviceEndpoint"]):
            def start(self, browser, contact_air=False):
                assert contact_air and browser == "/opt/altnet-browser/altnet-browser"
                self.launch(files, installed=installed)

            def copy(self, filename, dest):
                data = self.cmd("air_test_result", name=filename)
                Path(dest).write_bytes(base64.b64decode(data, validate=True))

        endpoint = InstalledClient
    parallel = room["parallel"]
    with ExitStack() as stack:
        nodes = []
        for name in ("node1", "node2"):
            client = endpoint(name, {"authTimeout":45, **config[name]})
            nodes.append(client)
            stack.callback(client.close)
        parallel(nodes, lambda e:e.start(config[e.name].get("browser","/opt/altnet-browser/altnet-browser"),contact_air=True))
        print("Ubuntu clients started",flush=True)
        a,b = nodes
        ids = parallel(nodes,lambda e:mesh["provision"](e,room["names"][e.name],secrets.token_urlsafe(24)))
        cards = parallel(nodes,lambda e:e.cmd("export"))
        def trust(e):
            other = b if e is a else a
            assert e.cmd("trust",token=cards[other.name],expected=ids[other.name],wrong=ids[e.name])
        parallel(nodes,trust)
        a.cmd("open_contact",id=ids[b.name])
        room["click"](a,"[data-air-invite-contact]")
        room["wait"](a,lambda s:s["phase"]=="choose")
        if installed:
            state = room["wait"](a,lambda s:any(label in s["text"] for label in (
                "Можно начать в HD","Начнём с","Приоритет голоса","HD пока не подтверждено")))
            if preview:
                a.cmd("air_screen")
                a.copy("air.png", preview)
            assert "Пиры" in state["text"] and "Можно начать в HD" in state["text"], "HD preflight failed"
            print("HD preflight passed",flush=True)
            assert state["selected"]==[ids[b.name]]
            room["click"](a,".fast-meter__exchange summary")
            room["wait"](a,lambda s:"Обмен точками входа" in s["text"])
            if preview:
                a.cmd("air_screen")
                a.copy("air.png",Path(preview).with_name("entry-settings.png"))
            room["click"](a,"[data-air-contacts] .fast-meter__exchange input")
            room["wait"](a,lambda s:"Обмен точками выключен" in s["text"])
            room["click"](a,"[data-air-contacts] .fast-meter__exchange input")
            state=room["wait"](a,lambda s:"Точки от контактов" in s["text"])
            assert state["selected"]==[ids[b.name]] and "Пиры" in state["text"]
            room["click"](a,".fast-meter__exchange summary")
            print("Fast entry controls passed",flush=True)
        room["action"](a,"create")
        room["wait"](b,lambda s:s["phase"]=="invited")
        room["action"](b,"accept")
        parallel(nodes,lambda e:room["wait"](e,lambda s:s["phase"]=="connected"))
        print("Two accepted participants",flush=True)
        assert a.cmd("hd_limit",send=True,format="1080p60")=="1080p60"
        assert b.cmd("hd_limit",send=False,format="720p30")=="720p30"
        time.sleep(1)  # Allow the recipient panel to advertise its new ceiling.
        parallel(nodes,lambda e:e.cmd("air_test_tones"))
        a.cmd("hd_pattern",color="#00ff00")
        a.cmd("hd_screen",start=True)
        tx = observe(a,lambda v:"720p" in v["common"] and "30" in v["common"])
        green = observe(b,lambda v:v["green"]>20 and v["purple"]<10)
        parallel(nodes,lambda e:e.cmd("record"))
        parallel(nodes,lambda e:e.cmd("play_duplex"))
        a.cmd("hd_pattern",color="#ff00ff")
        purple = observe(b,lambda v:v["purple"]>20 and v["green"]<10)
        assert all((v["width"],v["height"])==(1280,720) and "720p30" in v["format"] for v in (green,purple))
        time.sleep(4)
        with tempfile.TemporaryDirectory() as recordings:
            def measure(e):
                e.cmd("measure")
                raw=Path(recordings)/(e.name+".raw")
                e.copy("received.raw",raw)
                wav=raw.with_suffix(".wav")
                with wave.open(str(wav),"wb") as stream:
                    stream.setparams((1,2,16000,0,"NONE","not compressed"))
                    stream.writeframes(raw.read_bytes())
                other=b if e is a else a
                return room["room"]["check_sound"](wav,{other.name})
            audio=parallel(nodes,measure)
        parallel(nodes,lambda e:e.cmd("stop"))
        a.cmd("hd_screen",start=False)
        observe(b,lambda v:v["width"]==0)
        parallel(nodes,lambda e:room["wait"](e,lambda s:s["phase"]=="connected"))
        room["action"](a,"leave")
        return {"requested":"1080p60","agreed":"720p30","senderStatus":tx["common"],
                "width":purple["width"],"height":purple["height"],"greenSamples":green["green"],
                "purpleSamples":purple["purple"],"remoteCanvasRemoved":True,"voiceRoomConnected":True,"duplexAudio":audio}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connections",type=Path)
    parser.add_argument("result",type=Path)
    parser.add_argument("--installed-manifest",type=Path)
    parser.add_argument("--preview",type=Path)
    args=parser.parse_args()
    result=verify(json.loads(args.connections.read_text(encoding="utf-8-sig")),
                  installed=json.loads(args.installed_manifest.read_text()) if args.installed_manifest else None,
                  preview=args.preview)
    args.result.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print("PASS",result)
