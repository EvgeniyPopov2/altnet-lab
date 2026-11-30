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


def test(root,name):
    os.umask(0o077)
    if subprocess.check_output(["ip","-o","link","show"],text=True).count("\n")!=1:
        raise ValueError("Испытание требует отдельного пространства сети только с loopback")
    with ExitStack() as stack:
        wm=media["child"](stack,["openbox"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        stack.enter_context(media["sound"](root))
        browser=stack.enter_context(media["workspace"]["session"](root,headless=False,require_tor_status=False))
        def visible(text):
            return browser.panel("return win.document.body.innerText.includes(args[0]);",text)
        browser.panel("win.document.querySelector('button[title=\"Закрыть все\"]')?.click();return true;")
        tap(browser,'button[aria-label="Открыть сервер AltNet Dev"]')
        wait(lambda:browser.panel("return [...win.document.querySelectorAll('.altnet-channel-toggle,#altnet-server-channels button')].some(e=>e.getClientRects().length);"),"появление каналов сервера",25)
        if browser.panel("return [...win.document.querySelectorAll('.altnet-channel-toggle')].some(e=>e.getClientRects().length);"):
            tap(browser,".altnet-channel-toggle","Каналы сервера")
        tap(browser,'#altnet-server-channels button[title="Голосовой канал"]')
        wait(lambda:visible("Создать приглашение"),"анонимный Эфир",20)
        def invite_file():return root/"invite"
        if name=="node1":
            tap(browser,"button","Создать приглашение")
            link=wait(lambda:browser.panel("return win.document.querySelector('textarea[readonly]')?.value || '';"),
                      "одноразовое приглашение",35)
            invite_file().write_text(link)
            wait(lambda:visible("Принять звонок"),"приглашение принято гостем",205)
            tap(browser,"button","Принять звонок")
        else:
            wait(invite_file().is_file,"получение приглашения",120)
            tap(browser,".air-entry textarea")
            subprocess.run(["xdotool","type","--clearmodifiers","--delay","1","--file",str(invite_file())],check=True)
            wait(lambda:browser.panel("return !!win.document.querySelector('.air-entry textarea')?.value;"),"вставка ссылки",8)
            tap(browser,"button","Войти по приглашению")
        wait(lambda:visible("Включить микрофон"),"двусторонняя защита и микрофон выключен",165)
        audio=media["RecoveryAudio"](stack,name)
        time.sleep(.8)
        if audio.heard is not None:raise ValueError("Обнаружен звук до согласия")
        tap(browser,"button","Включить микрофон")
        wait(lambda:audio.steady is not None and audio.peer_heard is not None,"встречный звук на динамике",60)
        speaking=wait(lambda:visible("Собеседник говорит"),"индикатор голоса собеседника",15)
        (root/"passed").write_text(json.dumps({"peerAudio":True,"steadySeconds":1,"peerAcknowledged":True,
                                               "speakingIndicator":bool(speaking),"initiallyMuted":True}))
        wait((root/"finish").is_file,"завершение измерения второй стороной",100)
        tap(browser,"button","Выйти")
        wait(lambda:visible("Создать приглашение"),"закрытие комнаты",15)
        audio.close()


if __name__=="__main__":
    test(Path(sys.argv[1]),sys.argv[2])
