"""Временные экземпляры группового чата на трёх ВМ. Запускать по очереди."""
from contextlib import ExitStack, closing
from pathlib import Path
import ipaddress
import json
import re
import runpy
import sys
import tempfile

lab = runpy.run_path(str(Path(__file__).with_name("verify-cinema.py")))
check_hosts = runpy.run_path(str(Path(__file__).with_name("story-lab-hosts.py")))["check_story_hosts"]
test, run = lab["test"], lab["run"]


def main(out, profile, joint=False, sessions=False):
    if not __debug__ or profile not in ("fast", "anon"):
        raise ValueError("Нужен обычный запуск с проверками и профиль fast или anon")
    version = json.loads((out / "manifest.json").read_text())["package"]
    scenario = "sessions" if sessions else "joint" if joint else "groups"
    report = out / f"{scenario}-{profile}.json"
    assert not report.exists()
    with tempfile.TemporaryDirectory(dir=out) as d:
        path = Path(d)
        node = "node-v24.13.0-linux-x64.tar.xz"
        (path/node).hardlink_to(out/node)
        test["lab"]["prepare"](path)
    nodes = (1, 2, 3)
    with ExitStack() as stack:
        connections = [stack.enter_context(closing(test["ssh"](i))) for i in nodes]
        check_hosts(run, nodes, connections, version)
        homes, ips = [], []
        for c in connections:
            assert not run(c, "ss -Htnl 'sport = :17938'")
            home = run(c, "umask 077; mktemp -d /dev/shm/altnet-names.XXXXXXXX")
            assert re.fullmatch('/dev/shm/altnet-names[.][a-zA-Z0-9]{8}', home)
            homes.append(home)
            stack.callback(test["cleanup"], c, home)
            addr = run(c, "ip -6 -o address show dev tun0 scope global | awk '{print $4}'|cut -d/ -f1")
            assert ipaddress.ip_address(addr) in ipaddress.ip_network("200::/7")
            ips.append(addr)
        assert len(set(ips)) == 3
        lab["prior"]["prepare_clients"](out, connections, homes, "groups-codec.mjs")
        hashes = [run(c, "cd "+h+" && sha256sum codec.cjs").split()[0] for c, h in zip(connections, homes)]
        assert len(set(hashes)) == 1
        agents = [lab["Agent"](stack, c, h) for c, h in zip(connections, homes)]
        host, *guests = agents
        for i, a in enumerate(agents):
            a.send(dict(op="new", index=i, ips=ips, profile=profile))
        people = [a.read() for a in agents]
        port = host.call("setup", peers=people)
        endpoints = lab["rendezvous"](stack, connections, homes, port) if profile == "anon" else [None]*2
        for a, onion in zip(guests, endpoints):
            a.send(dict(op="setup", peers=people, port=port, onion=onion))
        assert [a.read() for a in guests] == [True, True]
        print(profile, "готовы три клиента", flush=True)
        if sessions:
            for stage in ("start", "showWarm", "showCreate", "showVote", "showCount", "showVerify",
                          "showStart", "showWatch", "showEnd", "showFinal"):
                for agent in ([host] if stage in ("start", "showCreate", "showCount", "showStart", "showEnd") else guests):
                    assert agent.call("server", stage=stage)
                print(profile, stage, flush=True)
            result = dict(package=version, profile=profile, participants=nodes, synthetic=True, codec=hashes[0],
                          invited=2, rsvp=3, votes=[0, 2], reminderWindows=2, realStart=True, viewers=2,
                          runningAtMs=16200, revoked=True, replayAndTamperRejected=True)
            stack.callback(report.write_text, json.dumps(result, indent=2))
            return
        if joint:
            for stage in ("start", "jointCreate", "jointAdd", "jointCollect", "jointRead", "jointRemove", "jointFinal"):
                for agent in ([host] if stage in ("start", "jointCreate", "jointCollect", "jointRemove") else guests):
                    assert agent.call("server", stage=stage)
                print(profile, stage, flush=True)
            result = dict(package=version, profile=profile, participants=nodes, synthetic=True, codec=hashes[0],
                          contributions=2, moderation=True, revoked=True, replayAndTamperRejected=True)
            stack.callback(report.write_text, json.dumps(result, indent=2))
            return
        runpy.run_path(str(Path(__file__).with_name("platform_gate.py")))["ready"]("groups")
        for n in range(1, 5):
            for a in guests:
                a.send(dict(op="round", round=n))
            assert [a.read() for a in guests] == [True, True]
            if n < 3:
                assert host.call("collect", round=n)
            elif n == 3:
                assert host.call("quit")
            print(profile, "проверен этап", n, flush=True)
        def op(index, stage, **kw):
            return agents[index].call("autonomy", stage=stage, **kw)

        assert op(0, "ticket") and op(2, "claim") and op(0, "grant")
        assert op(2, "muted") and op(0, "release")
        print(profile, "ссылка, права и временное ограничение проверены", flush=True)
        side = op(1, "join")
        assert isinstance(side, int) and 1024 < side < 65536
        endpoint = None
        if profile == "anon":
            # Второй независимый вход на node2. Только node3 получает авторизацию.
            def control(n, ports):
                script = "ports="+repr(ports)+"\n"+test["control"]
                return test["Agent"](stack, connections[n], homes[n], script, True)

            sender, guest = control(1, [side]), control(2, [])
            sender.read()
            key = guest.read()
            sender.send(key)
            guest.send(key)
            pair = sender.read()
            assert len(pair) == 1 and not guest.read()
            guest.send(pair)
            sender.send([])
            assert guest.read() and sender.read()
            endpoint = pair[0]
        assert op(2, "join", port=side, onion=endpoint) and op(1, "match")
        assert op(0, "sleep")
        assert not run(connections[0], "ss -Htnl 'sport = :"+str(port)+"'")
        assert op(1, "send") and op(2, "send")
        assert op(1, "preview") and op(2, "preview")
        assert op(1, "receipt") and op(2, "second") and op(1, "store")
        assert not run(connections[0], "ss -Htnl 'sport = :"+str(port)+"'")
        print(profile, "профиль владельца закрыт, сообщения и задачи получены на node2 и node3", flush=True)
        assert op(2, "sleep") and op(0, "resume")
        assert op(1, "original") and op(0, "ack")
        for count in (0, 6):
            assert op(1, "courier") and op(0, "reconcile", count=count)
        assert op(2, "resume") and op(1, "finish") and op(2, "finish")
        print(profile, "очередь доставлена при закрытом отправителе, состояние сверено", flush=True)
        extra = op(2, "extra")
        assert op(0, "admissions", extra=extra) and op(2, "applicant")
        assert op(0, "pending") and op(1, "admit") and op(0, "accepted")
        print(profile, "заявка подтверждена, два администратора с разными правами", flush=True)
        assert op(2, "flood") and op(0, "guarded") and op(2, "complain")
        assert op(0, "privateReport") and op(2, "quiet") and op(1, "moderate") and op(0, "revoked")
        assert op(1, "moderate") and op(0, "resolved") and op(2, "receiptReport")
        print(profile, "антиспам, жалоба, отзыв прав и квитанция проверены", flush=True)
        def server(index, stage):
            return agents[index].call("server", stage=stage)
        assert server(0,"start") and server(1,"join") and server(2,"join") and server(0,"votes")
        print(profile, "сервер, закрытая категория, два ответа на мероприятие и приватная жалоба проверены", flush=True)
        assert server(1,"moderate") and server(0,"limited") and server(2,"delayed") and server(0,"stale")
        assert server(1,"after") and server(2,"after") and server(0,"resume")
        print(profile, "модерация, отложенная запись, снятие роли и отмена мероприятия проверены", flush=True)
        assert server(0,"issueServer") and server(2,"claimServer") and server(0,"defense")
        assert server(2,"spam") and server(0,"lift")
        print(profile, "одноразовая серверная ссылка и антиспам проверены", flush=True)
        assert server(1,"dutyJoin") and server(2,"dutyJoin") and server(1,"dutyAccept")
        assert server(0,"dutySync") and server(1,"dutyRead") and server(2,"dutyRead")
        assert op(0,"sleep")
        assert not run(connections[0], "ss -Htnl 'sport = :"+str(port)+"'")
        assert server(1,"patrol") and server(2,"enforce")
        assert op(1,"sleep") and op(0,"resume")
        assert server(2,"relayPatrol") and server(0,"verifyPatrol")
        assert op(1,"resume")
        print(profile, "сервер, скрытие записи и ограничение без владельца, сверка без модератора и повторная доставка проверены", flush=True)
        assert op(0, "councilSetup") and op(1, "councilVote") and op(2, "councilVote")
        assert op(0, "councilApply")
        chunks = []
        for n in (1, 2):
            for count in range(1, 6):
                complete = op(n, "councilCopy")
                assert op(0, "councilAck"+str(n)) == complete
                if complete:
                    break
            assert complete and count >= 2
            chunks.append(count)
        print(profile, "подтверждены две зашифрованные копии, число частей", chunks, flush=True)
        assert op(1, "councilActive") and op(2, "councilActive")
        print(profile, "решение принято только с двумя подписями, ранний захват отклонён", flush=True)
        assert op(0, "sleep")
        assert not run(connections[0], "ss -Htnl 'sport = :"+str(port)+"'")
        assert op(2, "councilWitness") and op(1, "councilRecover") and op(2, "councilFollow")
        assert not run(connections[0], "ss -Htnl 'sport = :"+str(port)+"'")
        print(profile, "восстановление при закрытом владельце, часы клиентов +49 ч, прежний источник отклонён", flush=True)
        assert op(0, "resume")
        assert op(0,"reopenWriter") and op(1,"prepareShift") and op(2,"prepareShift")
        assert op(0,"sleep")
        assert not run(connections[0], "ss -Htnl 'sport = :"+str(port)+"'")
        assert op(1,"offlineBan") and op(2,"observeBan")
        assert op(0,"resume") and op(1,"original") and op(0,"recordBan")
        assert op(1,"prepareShift") and op(2,"prepareShift")
        print(profile, "ограничение записи без владельца и сверка после возврата", flush=True)
        assert op(0,"handoff",mode="shift") and op(1,"take",mode="shift")
        assert op(0,"sleep")
        assert not run(connections[0], "ss -Htnl 'sport = :"+str(port)+"'")
        assert op(2,"follow",mode="shift") and op(1,"acting") and op(2,"during")
        print(profile, "временный управляющий получил сообщение и применил ограничение без владельца", flush=True)
        assert op(0,"resume") and op(1,"handoff",mode="return") and op(0,"take",mode="return")
        assert op(1,"follow",mode="return") and op(2,"follow",mode="return")
        assert op(0,"handoff",mode="transfer") and op(1,"take",mode="transfer")
        assert op(2,"follow",mode="transfer")
        print(profile, "управление возвращено, затем владение передано навсегда", flush=True)
        card=op(1,"loss")
        assert op(2,"newCard",card=card)
        print(profile, "профиль и группа восстановлены, прежнее устройство отозвано", flush=True)
    with report.open("x") as f:
        json.dump(dict(vmByParticipant=nodes, synthetic=True, profile=profile, testBundle=hashes[0],
                       basePackage=version, transport="Tor authorized onions" if profile == "anon" else "Yggdrasil test sockets",
                       quorum=True, duplicateVoteIgnored=True, singleVoteRejected=True, earlyElectionRejected=True,
                       serverReminders=True, serverPatrol=True, serverOneUse=True, serverSpam=True, serverRelay=True, serverQueueResumed=True, serverRsvp=2, serverRestricted=True, serverReport=True, serverRevoked=True, serverCancelled=True,
                       archivePosts=97, archiveChunks=chunks, joinedWithoutInvite=True, duplicateAckIgnored=True,
                       councilRecovery=True, formerCouncilSourceRejected=True, simulatedHours=49,
                       offlineRestriction=True, actingOwner=True, returned=True, transferred=True,
                       recoveredOwner=True, revokedDeviceRejected=True, formerOwnerRejected=True,
                       adminScopes=2, fourthProfileOn=3, admissionReviewed=True, spamStopped=True, denialRateChecked=True, attachmentsPaused=True, privateReport=True,
                       staleOfficerRejected=True, reportReceipt=True, independentRoles=True, filteredChannels=True, pinnedTopic=True, messages=2, moderatedRemoval=True,
                       deviceTicketOnce=True, permissionCheck=True, pauseRejected=True, ownerLocked=True,
                       peerPreview=True, offlineMessages=8, forwardedSegments=2, senderLockedOnRelay=True, encryptedBallot=True, audit=True, convergence=True,
                       pollCounts=[[1, 1], [0, 1]], tasksCompleted=2, protectedPreferences=True, lockTopic=True,
                       replayIgnored=True, tamperRejected=True, otherProfileRejected=True, leaveAndDemotion=True), f, indent=2)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True), sys.argv[2], "--joint" in sys.argv[3:], "--sessions" in sys.argv[3:])
