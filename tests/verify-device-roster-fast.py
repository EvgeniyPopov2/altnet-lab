"""Изолированные устройства: автоматическая доставка roster через Yggdrasil."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import runpy
import secrets

base = runpy.run_path(str(Path(__file__).with_name("verify-device-sync-fast.py")))
mesh, wait = base["mesh"], base["wait"]
CID_B = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3uyhfiikvcdp63prcxm26fwh4"
CID_C = "bafybeihdwdcefgh4dqkjv67uzcmw7ojee6xedzdetojuzjevtenxquvyku"


def run(args):
    config = json.loads(args.connections.read_text(encoding="utf-8-sig"))
    native=runpy.run_path(str(Path(__file__).with_name("device-sync-stage.py"))) if getattr(args,"dist",None) else None
    if native:
        files=native["bundle"](args.dist)
    else:
        overlays = json.loads(args.overlays.read_text(encoding="utf-8"))
        assert set(overlays) == {"node1", "node2", "node3"}
    args.out.mkdir(parents=True, exist_ok=False)
    report = {"schema": "altnet-own-roster-auto-three-ubuntu-v1", "syntheticProfiles": True,
              "network": "Yggdrasil", "manualDataSetup": True, "checks": {}, "accepted": False}
    checks = report["checks"]
    try:
        with ExitStack() as stack:
            def connect(name, via=None):
                ep = (native["DeviceEndpoint"] if native else mesh["Endpoint"])(name, {"authTimeout": 90, "bannerTimeout": 60, **config[name]}, via)
                stack.callback(ep.close)
                ep.ssh.get_transport().set_keepalive(15)
                if native:
                    ep.launch(files)
                    report["buildSha256"]=ep.stage.hashes["omni.ja"]
                else:ep.start("/opt/altnet-browser/altnet-browser", contact_air=True, overlay=overlays[name])
                return ep
            a = connect("node1")
            relay = connect("node3", a.ssh.get_transport() if config["node3"].get("privateHost") else None)
            via2 = a.ssh.get_transport() if config["node2"].get("privateHost") else None
            b = connect("node2", via2)
            p1, p2, p3, pr = [secrets.token_urlsafe(24) for _ in range(4)]
            identity = mesh["provision"](a, "Основное устройство", p1)
            relay_id = mesh["provision"](relay, "Проверенный посредник", pr)
            assert a.cmd("trust", token=relay.cmd("export"), expected=relay_id, wrong=identity)
            assert relay.cmd("trust", token=a.cmd("export"), expected=identity, wrong=relay_id)
            req = b.cmd("enroll_request", deviceName="Второе", password=p2)
            a.cmd("persona", profile="fast")
            response = a.cmd("approve", request=req["request"], code=req["code"])
            assert b.cmd("finish", response=response, fingerprint=identity, password=p2)["fingerprint"] == identity
            aid = a.cmd("persona", profile="fast")["device"]
            bid = b.cmd("persona", profile="fast")["device"]
            assert relay.cmd("trust", token=a.cmd("export"), expected=identity, wrong=relay_id)
            assert a.cmd("device_sync_auto", enabled=True) and b.cmd("device_sync_auto", enabled=True)
            wait(lambda: a.cmd("device_sync_auto_status", device=bid), lambda s: s.get("route") == "connected", "маршрут через проверенного посредника")
            wait(lambda: a.cmd("device_sync_auto_status", device=bid), lambda s: s.get("state") == "accepted" and s.get("kind") == "data", "исходные данные подтверждены")
            checks["authenticatedRelayRoute"] = True
            print("этап: исходные данные доставлены по Yggdrasil", flush=True)

            # A second isolated session on node2 represents a third device, not
            # an additional host or a direct route injected into the clients.
            c = connect("node2", via2)
            req = c.cmd("enroll_request", deviceName="Третье", password=p3)
            a.cmd("restart")
            assert a.cmd("unlock", password=p1) == identity
            a.cmd("persona", profile="fast")
            response = a.cmd("approve", request=req["request"], code=req["code"])
            assert c.cmd("finish", response=response, fingerprint=identity, password=p3)["fingerprint"] == identity
            cid = c.cmd("persona", profile="fast")["device"]
            assert relay.cmd("trust", token=a.cmd("export"), expected=identity, wrong=relay_id)
            wait(lambda: b.cmd("devices"), lambda rows: any(d["id"] == cid and not d["revoked"] for d in rows), "автоматическое добавление третьего устройства")
            checks["rosterExtensionAutomaticallyDelivered"] = True
            print("этап: новая карточка доставлена автоматически", flush=True)

            assert a.cmd("device_sync_auto", enabled=False) and b.cmd("device_sync_auto", enabled=False)
            b.cmd("reputation_set", profile="fast", cid=CID_B, label="Локальные данные B", mark="trusted")
            c.cmd("reputation_set", profile="fast", cid=CID_C, label="Получено от C", mark="caution")
            for target, device in ((a, aid), (b, bid)):
                packet = c.cmd("device_sync_create", profile="fast", device=device)
                assert target.cmd("device_sync_receive", profile="fast", device=cid, packet=packet)
            a.cmd("persona", profile="fast")
            a.cmd("revoke", id=cid)
            assert relay.cmd("trust", token=a.cmd("export"), expected=identity, wrong=relay_id)
            assert a.cmd("device_sync_auto", enabled=True) and b.cmd("device_sync_auto", enabled=True)
            wait(lambda: b.cmd("devices"), lambda rows: any(d["id"] == cid and d["revoked"] for d in rows), "автоматическая доставка отзыва")
            wait(lambda: a.cmd("device_sync_auto_status", device=bid),
                 lambda s: s.get("kind") == "data" and s.get("state") == "accepted", "подтверждение истории после отзыва")
            assert {"Локальные данные B", "Получено от C"}.issubset({r["label"] for r in b.cmd("reputation_read", profile="fast")})
            checks["revocationAutomaticallyDeliveredWithoutDataLoss"] = True
            wait(lambda:a.cmd("reputation_read",profile="fast"),
                 lambda rows:any(r["label"]=="Локальные данные B" for r in rows),"доставка независимой записи после отзыва")
            checks["dataAcknowledgementAfterRevocation"] = True
            print("этап: отзыв доставлен, сохранённые данные не потеряны", flush=True)
            b.cmd("restart")
            assert b.cmd("unlock", password=p2) == identity
            b.cmd("persona", profile="fast")
            assert any(d["id"] == cid and d["revoked"] for d in b.cmd("devices"))
            assert {"Локальные данные B", "Получено от C"}.issubset({r["label"] for r in b.cmd("reputation_read", profile="fast")})
            checks["restartPreservesRosterAndData"] = True
            b.cmd("reputation_delete",profile="fast",label="Получено от C")
            wait(lambda:a.cmd("reputation_read",profile="fast"),
                 lambda rows:{r["label"] for r in rows}=={"Локальные данные B"},"удаление отметки после перезапуска")
            a.cmd("reputation_set",profile="fast",cid=CID_C,label="После отзыва",mark="trusted")
            wait(lambda:b.cmd("reputation_read",profile="fast"),
                 lambda rows:{r["label"] for r in rows}=={"Локальные данные B","После отзыва"},"новая отметка в обратную сторону")
            checks["deleteAndRecreateBetweenSurvivors"]=True
            report["accepted"] = all(checks.values())
    except Exception as exc:
        report["error"] = type(exc).__name__
        raise
    finally:
        (args.out / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("connections", type=Path)
    p.add_argument("overlays", type=Path,nargs="?")
    p.add_argument("out", type=Path)
    p.add_argument("--dist",type=Path)
    run(p.parse_args())
