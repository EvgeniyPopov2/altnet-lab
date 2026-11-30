"""Одна сторона испытания на Ubuntu. Корреспондент получает файл invite по отдельному тестовому каналу."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time

media=runpy.run_path(str(Path(__file__).with_name("ubuntu-voice-room.py")))
tap,wait=media["tap"],media["wait"]


def recovery_series(root, name, stack, visible, audio):
    results=[]
    for index in range(1,4):
        marker=root/f"round-{index}"
        wait(marker.with_suffix(".cut").is_file,"начало обрыва",530 if index==1 else 120)
        wait(lambda:visible("Восстанавливаем звонок"),"обнаружение обрыва",40)
        wait(lambda:audio.quiet_frames>=15,"тишина на динамике",25)
        audio.close()
        wait(lambda:not subprocess.check_output(["pactl","list","short","source-outputs"]).strip(),
             "освобождение микрофона во время обрыва",12)
        audio=media["RecoveryAudio"](stack,name,marker_shift=index*50)
        marker.with_suffix(".quiet").touch()
        restored=marker.with_suffix(".restored")
        wait(restored.is_file,"запуск Tor",100)
        started=float(restored.read_text())
        wait(lambda:audio.steady is not None and audio.peer_heard is not None,"новый встречный сигнал и подтверждение",185)
        wait(lambda:visible("Собеседник говорит"),"индикатор собеседника",15)
        assert started <= audio.heard <= audio.steady and started <= audio.peer_heard
        paths=[f for f in (root/"diag").glob("anonymous-*-*") if f.stat().st_mtime >= started]
        row={"round":index,"firstAudioSeconds":round(audio.heard-started,3),
             "steadyAudioSeconds":round(audio.steady-started,3),
             "acknowledgedSeconds":round(audio.peer_heard-started,3),
             "path":max(paths,key=lambda f:f.stat().st_mtime).name.split("-")[1] if paths else None}
        for field,event in (("onionStreamSeconds","recovery-onion-stream"),("pinnedTLSSeconds","recovery-pinned-tls"),
                            ("reserveOnionSeconds","reserve-onion-stream"),("reserveTLSSeconds","reserve-pinned-tls")):
            stamps=[f.stat().st_mtime for f in (root/"diag").glob(event+"-*")]
            first=min((stamp for stamp in stamps if stamp>=started),default=None)
            if first is not None:row[field]=round(first-started,3)
        results.append(row)
        marker.with_suffix(".done").write_text(json.dumps(row))
    return audio,results


def test(root,name,recovery=False,leave_offline=False,series=False,reserve=False,dual_loss=False,warm_only=False):
    os.umask(0o077)
    if subprocess.check_output(["ip","-o","link","show"],text=True).count("\n")!=1:
        raise ValueError("Испытание требует отдельного пространства сети только с loopback")
    if series or warm_only:
        (root/"diag").mkdir(mode=0o700)
        os.environ["ALTNET_AIR_DIAGNOSTICS"]=str(root/"diag")
    with ExitStack() as stack:
        wm=media["child"](stack,["openbox"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        stack.enter_context(media["sound"](root))
        browser=stack.enter_context(media["workspace"]["session"](root,headless=False,require_tor_status=False))
        last_status=None
        def visible(text):
            nonlocal last_status
            found,status=browser.panel("""
                return [win.document.body.innerText.includes(args[0]),
                        win.document.querySelector('.air-entry [role="status"]')?.textContent || ''];""",text)
            if status and status!=last_status:
                print(status, flush=True)
                last_status=status
            if text=="Резерв Tor готов" and browser.panel('return win.document.body.innerText.includes("Резерв недоступен")'):
                raise RuntimeError("Резерв Tor недоступен в испытании")
            if status.startswith("Связь через Tor недоступна"):
                raise RuntimeError(status)
            return found
        browser.panel("win.document.querySelector('button[title=\"Закрыть все\"]')?.click();return true;")
        tap(browser,'button[aria-label="Открыть сервер AltNet Dev"]')
        wait(lambda:browser.panel("return [...win.document.querySelectorAll('.altnet-channel-toggle,#altnet-server-channels button')].some(e=>e.getClientRects().length);"),"появление каналов сервера",25)
        if browser.panel("return [...win.document.querySelectorAll('.altnet-channel-toggle')].some(e=>e.getClientRects().length);"):
            tap(browser,".altnet-channel-toggle","Каналы сервера")
        tap(browser,'#altnet-server-channels button[title="Голосовой канал"]')
        wait(lambda:visible("Создать приглашение"),"анонимный Эфир",20)
        def invite_file():return root/"invite"
        if name=="node1":
            if reserve:
                assert browser.panel('return win.document.querySelector(\'.air-entry input[type="checkbox"]\')?.checked === false;')
                tap(browser,'.air-entry input[type="checkbox"]')
            tap(browser,"button","Создать приглашение")
            link=wait(lambda:browser.panel("return win.document.querySelector('textarea[readonly]')?.value || '';"),
                      "одноразовое приглашение",35)
            invite_file().write_text(link)
            wait(lambda:visible("Принять звонок"),"приглашение принято гостем",285)
            tap(browser,"button","Принять звонок")
        else:
            wait(invite_file().is_file,"получение приглашения",120)
            tap(browser,".air-entry textarea")
            subprocess.run(["xdotool","type","--clearmodifiers","--delay","1","--file",str(invite_file())],check=True)
            wait(lambda:browser.panel("return win.document.querySelector('.air-entry textarea')?.value===args[0];",invite_file().read_text()),"точная вставка ссылки",8)
            tap(browser,"button","Войти по приглашению")
        wait(lambda:visible("Включить микрофон"),"двусторонняя защита и микрофон выключен",290)
        audio=media["RecoveryAudio"](stack,name)
        if recovery:
            (root/"muted-ready").touch()
            wait((root/"check-muted").is_file,"оба участника выключили микрофоны",180)
        time.sleep(.8)
        if audio.heard is not None:raise ValueError("Обнаружен звук до согласия")
        if recovery:
            (root/"quiet").touch()
            wait((root/"enable-mic").is_file,"тишина проверена с обеих сторон",30)
        tap(browser,"button","Включить микрофон")
        wait(lambda:visible("Выключить микрофон"),"подтверждение включения микрофона в интерфейсе",15)
        report={"initiallyMuted":True,"microphoneEnabled":True}
        if not leave_offline:
            def duplex():
                visible("Голосовой канал через Tor установлен")
                return audio.steady is not None and audio.peer_heard is not None
            wait(duplex,"встречный звук на динамике",140)
            speaking=wait(lambda:visible("Собеседник говорит"),"индикатор голоса собеседника",15)
            report.update(peerAudio=True,steadySeconds=1,peerAcknowledged=True,speakingIndicator=bool(speaking))
        if recovery:
            invite_file().unlink(missing_ok=True)
            if reserve and name=="node1":
                wait(lambda:visible("Резерв Tor готов"),"подготовка резерва",480)
                (root/"reserve-ready").touch()
                def first(event):
                    return min((p.stat().st_mtime for p in (root/"diag").glob(event+"-*")),default=None)
                began,ready=first("anonymous-primary"),first("standby-confirmed")
                if warm_only and (began is None or ready is None):
                    raise AssertionError("Нет отметок начала звонка и готовности резерва")
                if began is not None and ready is not None:
                    report["reserveWarmupSeconds"]=round(ready-began,3)
                    report["usedSequentialFallback"]=first("standby-fallback") is not None
            (root/"connected").touch()
            if series:
                audio,report["rounds"]=recovery_series(root,name,stack,visible,audio)
            elif not warm_only:
                # Естественная пауза до подтверждения второго динамика не является обрывом стенда.
                wait((root/"cut").is_file,"стенд начал контролируемый обрыв",180)
                wait(lambda:visible("Восстанавливаем звонок"),"сообщение об обрыве Tor",150)
                if not leave_offline:
                    wait(lambda:audio.quiet_frames>=15,"тишина во время обрыва",15)
                audio.close()
                if leave_offline:
                    wait(lambda:not subprocess.check_output(["pactl","list","short","source-outputs"]).strip(),
                         "освобождение микрофона при обрыве",12)
                (root/"interrupted").touch()
                if leave_offline:
                    tap(browser,"button","Выйти")
                    wait(lambda:visible("Создать приглашение"),"выход при недоступном Tor",12)
                    (root/"left").touch()
                wait((root/"restored").is_file,"запуск Tor на стенде",100)
                if leave_offline:
                    time.sleep(8)
                    assert visible("Создать приглашение") and not visible("Восстанавливаем звонок")
                    # Выборка по точным аргументам процесса исключает Python самого испытания.
                    for args in Path("/proc").glob("[0-9]*/cmdline"):
                        try: running=args.read_bytes().split(b"\0")
                        except (OSError,PermissionError): continue
                        if b"--anonymous-air" in running:
                            raise AssertionError("Обработчик звонка пережил явный выход")
                    (root/"passed").write_text(json.dumps(dict(report,leftOffline=True)))
                    return
                # Новый счётчик слышит только сигнал после перезапуска Tor.
                audio=media["RecoveryAudio"](stack,name)
                wait(lambda:visible("Голосовой канал через Tor установлен"),"возвращение в ту же комнату",185)
                wait(lambda:audio.steady is not None and audio.peer_heard is not None,"звук после восстановления",28)
                wait(lambda:visible("Собеседник говорит"),"индикатор после восстановления",15)
                since=float((root/"restored").read_text())
                report.update(recovered=True,firstAudioSeconds=round(audio.heard-since,2),
                              confirmedSeconds=round(audio.peer_heard-since,2))
        if reserve and series:report["withinTenSeconds"]=all(r["firstAudioSeconds"]<=10 for r in report["rounds"])
        (root/"passed").write_text(json.dumps(report))
        wait((root/"finish").is_file,"завершение измерения второй стороной",520 if warm_only else 100)
        if recovery and name=="node1":
            wait(lambda:visible("Звонок завершён"),"выход собеседника",25)
            tap(browser,"button","Закрыть")
        else:
            tap(browser,"button","Выйти")
        wait(lambda:visible("Создать приглашение"),"закрытие комнаты",15)
        audio.close()
        if reserve and series and not dual_loss and not report["withinTenSeconds"]:raise AssertionError("Превышено 10 секунд до звука")


if __name__=="__main__":
    modes={"--recovery","--leave-offline","--series","--series-reserve","--series-dual-loss","--warmup"}
    options=sys.argv[3:]
    if options and (len(options)!=1 or options[0] not in modes):
        raise ValueError("Неизвестный режим испытания")
    mode=options[0] if options else None
    test(Path(sys.argv[1]),sys.argv[2],recovery=bool(mode),leave_offline=mode=="--leave-offline",
         series=mode in {"--series","--series-reserve","--series-dual-loss"},
         reserve=mode in {"--series-reserve","--series-dual-loss","--warmup"},
         dual_loss=mode=="--series-dual-loss",warm_only=mode=="--warmup")
