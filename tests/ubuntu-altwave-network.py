"""AltWave на одноразовых профилях. Приёмники получают только контакт и CID."""
from contextlib import contextmanager
from pathlib import Path
import array
import base64
import json
import os
import re
import runpy
import secrets
import socket
import subprocess
import sys
import time
import traceback

src = Path(__file__).parent
mail = runpy.run_path(str(src/"ubuntu-mailbox-guest.py"))
ws, click, wait = mail["ws"], mail["click"], mail["wait"]
folder = Path.home()
profile, mode, node = sys.argv[1:4]
cinema = sys.argv[4:] == ["cinema"]
soak = sys.argv[4:] == ["soak"]
album = soak or sys.argv[4:] == ["album"]
assert profile in ("anon", "fast") and mode in ("online", "offline")
assert folder == Path("/tmp/home") and folder.stat().st_uid == os.getuid() != 0
assert re.fullmatch("node[123]", node) and socket.gethostname() == node
assert not (folder/"finished").exists()
os.umask(0o077)
stage = "boot"


def emit(event, **fields):
    print(json.dumps(dict(event=event, **fields)), flush=True)


def receive():
    line = sys.stdin.readline(12000000 if cinema else 3000000 if album else 300000)
    if not line:
        raise EOFError()
    return json.loads(line)


def step(value):
    global stage
    stage = value


def shown(selector):
    return b.panel("return !!win.document.querySelector(args[0])?.getClientRects().length", selector)


def diagnostic():
    return b.panel("""return [...win.document.querySelectorAll('.aw-download small,.vh-page [role=alert],.tc-film [role=alert],[data-fast-store] [role=status]')].map(e=>e.innerText).join(' ').slice(0,170)""")

def see(selector, timeout=30):
    step(selector)
    def visible():
        if shown(selector):
            return True
        if selector.startswith("[data-video-player") and shown(".vh-page > [role=alert]"):
            raise RuntimeError(diagnostic())
        return False
    wait(visible, selector, timeout)


def tap(selector):
    see(selector)
    target=selector.removesuffix(":enabled")
    for attempt in range(3):
        try:
            click(b,target)
            return
        except (RuntimeError,AssertionError):
            if attempt==2:
                diag=b.panel("""
                  const el=win.document.querySelector(args[0]);
                  if(!el)return "missing";
                  const r=el.getBoundingClientRect();
                  const hit=win.document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
                  return [el.disabled,r.width,r.height,hit?.tagName,String(hit?.className).slice(0,40)];
                """,target)
                raise RuntimeError("hit "+str(diag))
            time.sleep(.6)


def route(section):
    b.panel("win.location.hash='#section/'+args[0];return true;", section)


def put(selector, value):
    assert b.panel("""
        const el=win.document.querySelector(args[0]);
        const obj=el.tagName==='SELECT'?content.HTMLSelectElement:
          el.tagName==='TEXTAREA'?content.HTMLTextAreaElement:content.HTMLInputElement;
        Object.getOwnPropertyDescriptor(obj.prototype,'value').set.call(el,args[1]);
        for(const kind of ['input','change'])el.dispatchEvent(new content.Event(kind,Cu.cloneInto({bubbles:true},content)));
        return el.value===args[1];
    """, selector, value)


def register_fast(password):
    step("registration")
    panel=runpy.run_path(str(src/"ubuntu-identity-guest.py"))["Panel"](b)
    ident=panel.handle("register",dict(name="Гость "+node,callsign="Гость "+node,
        fastName="Станция "+node,fastCallsign="Волна "+node,deviceName="Стенд",password=password))
    step("export-route")
    token=panel.handle("export",{})
    emit("card",card={"token":token,"issuer":ident})
    peers=receive()["peers"]
    assert len({ident,*(p["issuer"] for p in peers)})==3
    step("verify-route")
    for p in peers:
        assert panel.handle("trust",dict(token=p["token"],wrong=ident,expected=p["issuer"]))
    return peers


def prepare(password):
    step("new-account")
    assert b.panel("return (await win.altNetRecords.batch('altnet-account-v1',[{op:'read',key:'current'}]))[0]===null;")
    card = mail["begin_identity"](b, (src/"mailbox-fixture.js").read_text(), password)
    emit("card", card=card)
    peers = receive()["peers"]
    assert len(peers) == 2 and len({c["issuer"] for c in [card, *peers]}) == 3
    row = mail["finish_identity"](b, peers)
    assert b.panel("return (await win.altNetRecords.batch('altnet-account-v1',[{op:'put',key:'current',value:{expected:0,next:args[0]}}]))[0]===true;", row)
    return peers


def login(password):
    step("login")
    route("profile")
    see("[data-identity-action=unlock]")
    b.panel("win.document.querySelector('[data-identity-field=password]').value=args[0];return true;", password)
    tap("[data-identity-action=unlock]")
    see("[data-identity-action=lock]", 55)
    assert b.panel("return (await win.altNetSecurity.read()).profile===args[0]", profile)
    b.panel("""win.document.querySelector('button[title="Закрыть все"]')?.click();return true;""")
    time.sleep(.5)


def connect(peers):
    if profile == "anon":
        route("reputation")
        see("[data-mail-peer]")
        tap('.rep-item button[aria-label^="Поделиться"],[data-reputation-withdrawn] button')
        for p in peers:
            step("pair")
            mail["select"](p["issuer"]+"/"+p["device"])
            mail["action"]("auto", {})
        step("onion")
        last = None
        deadline = time.monotonic()+300
        while time.monotonic() < deadline:
            status = mail["state"]()
            state = (status["phase"], status["paired"])
            if last != state:
                emit("progress", phase=state[0], paired=state[1])
                last = state
            if state == ("listening", 2):
                step("exchange-cards")
                for p in peers:
                    peer=p["issuer"]+"/"+p["device"]
                    mail["select"](peer)
                    mail["action"]("cards", {"peer":peer})
                wait(lambda:b.panel("""
                    const s=await win.altNetSecurity.mailStatus();
                    return s?.peers?.filter(p=>p.cards&&p.cardReady).length===2;
                """), "signed cards", 240)
                return
            time.sleep(2)
        raise TimeoutError("Tor")
    step("wait-contacts")
    panel=runpy.run_path(str(src/"ubuntu-identity-guest.py"))["Panel"](b)
    for p in peers:
        wait(lambda:panel.handle("reputation_network_ready",{"contact":p["issuer"]}),"verified route",55)
    see("[data-fast-store]")
    b.panel("win.document.querySelector('[data-fast-store]').open=true;return true;")
    see("[data-fast-contacts]")
    for name, value in [("directory","/tmp/home"), ("quota","1"), ("reserve","0")]:
        selector="[data-fast-"+name+"]"
        tap(selector)
        subprocess.run(["xdotool","key","--clearmodifiers","ctrl+a"],check=True)
        subprocess.run(["xdotool","type","--delay","28",value],check=True)
        assert b.panel("return win.document.querySelector(args[0]).value===args[1]",selector,value)
    tap("[data-fast-save]:enabled")
    see("[data-fast-auto]:enabled")
    if not b.panel("return win.document.querySelector('[data-fast-auto]').checked"):
        tap("[data-fast-auto]")
        tap("[data-fast-apply]:enabled")
    see("[data-fast-traffic]")
    b.panel("win.document.querySelector('[data-fast-store]').open=false;return true;")


def media_section():
    name="video" if cinema else "music"
    route(name)
    see('[data-media-section='+name+'][data-video-hub='+profile+']')


def publish(index=0):
    if profile == "anon" and not index:
        tap("[data-tor-copies]")
        tap('[data-copy-preset="128"]')
        tap("[data-copy-apply]")
        wait(lambda: mail["replica_state"]()[0] == 128*1024**2, "quota", 20)
        tap("dialog[open] [data-copy-close]")
    media_section()
    if not shown("[data-film-files]"):
        tap(".vh-page>header .vh-primary")
    see("[data-film-files]")
    step("prepare-video" if cinema else "prepare-audio")
    raw = receive()["film" if cinema else "song"]
    assert 5000 < len(raw) < (11500000 if cinema else 2400000 if album else 280000)
    put("[data-film-title]", "AltWave "+node+" "+profile+" "+str(index+1))
    for pos in range(0,len(raw),100000):
        assert b.panel("win.__audio=(win.__audio||'')+args[0];return true;",raw[pos:pos+100000])
    assert b.panel("""
        const el=win.document.querySelector("[data-film-files]"), dt=new content.DataTransfer();
        const a=Uint8Array.from(atob(win.__audio),x=>x.charCodeAt(0));
        delete win.__audio;
        dt.items.add(new content.File(Cu.cloneInto([a],content),"media.webm",Cu.cloneInto({type:args[0]},content)));
        el.files=dt.files;
        el.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));
        return el.files.length===1;
    ""","video/webm" if cinema else "audio/webm")
    see("[data-film-encoding]")
    put("[data-film-encoding]", "source")
    tap("[data-film-prepare]:enabled")
    see("[data-film-store]:enabled", 40)
    cid = b.panel("return win.document.querySelector('[data-film-root]').textContent.slice(7)")
    assert re.fullmatch("b[a-z2-7]{58}", cid)
    tap("[data-film-store]")
    see("[data-film-result=saved]", 90)
    assert b.panel("""
        const [u]=await win.altNetRecords.batch(args[0],Cu.cloneInto([{op:'status',key:''}],content));
        return !!u.items?.some(r=>r.cid===args[1])&&(args[0]==="tor-replica-settings"||u.contacts?.automatic===true);
    ""","tor-replica-settings" if profile=="anon" else "replica-settings",cid)
    emit("published",cid=cid)
    return cid


def traffic():
    # Нативные счётчики принадлежат именно выбранному сетевому сеансу.
    info=b.panel("""
        const call=async op=>(await win.altNetRecords.batch('media-storage',Cu.cloneInto([op],content)))[0];
        const {ticket}=await call({op:"queue",key:""});
        const {profile,incoming,outgoing}=await call({op:"traffic",key:"",value:{ticket}});
        return [profile,incoming,outgoing];
    """)
    assert info[0]==profile
    return info[1:]


def check_remote(cid):
    media_section()
    assert re.fullmatch("b[a-z2-7]{58}", cid)
    step("check-empty")
    assert b.panel("""
        const [u]=await win.altNetRecords.batch(args[0],Cu.cloneInto([{op:'status',key:''}],content));
        return !!u.items&&!u.items.some(r=>r.cid===args[1]);
    ""","tor-replica-settings" if profile=="anon" else "replica-settings",cid)


def open_link(cid):
    tap("[data-video-link]")
    see("[data-video-address]")
    put("[data-video-address]", "ipfs://"+cid)
    started = time.monotonic()
    tap(".vh-page form button:enabled")
    deck = '[data-video-player="'+cid+'"]'
    see(deck, 120)
    return deck,started


def open_remote(cid):
    check_remote(cid)
    return open_link(cid)


def artwork(section, full=False):
    selector=section+' input[type="file"]'
    see(selector)
    assert b.panel("""
        const el=win.document.querySelector(args[0]), dt=new content.DataTransfer();
        const canvas=win.document.createElement('canvas');
        canvas.width=args[1]?1920:480;canvas.height=args[1]?1080:270;
        const ctx=canvas.getContext('2d');
        ctx.fillStyle='#336688';ctx.fillRect(0,0,canvas.width,canvas.height);
        if(args[1]){
          ctx.fillStyle='#ebefcc';
          for(let x=0;x<canvas.width;x+=12)ctx.fillRect(x,640+Math.round(160*Math.sin(x/90)),3,398);
          ctx.font='bold 120px sans-serif';ctx.fillText('ALTNET / '+args[2],128,410);
        }
        ctx.fillStyle='#ffaa44';ctx.fillRect(210,0,60,270);
        const a=Uint8Array.from(atob(canvas.toDataURL('image/png').split(',')[1]),x=>x.charCodeAt(0));
        dt.items.add(new content.File(Cu.cloneInto([a],content),"poster.png",Cu.cloneInto({type:"image/png"},content)));
        el.files=dt.files;
        el.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));
        return true;
    """,selector,full,node)
    see(section+" canvas.vc-poster")


def channel_exchange(own,cid):
    # Отдельные одноразовые профили. Адрес получателя и файл не передаются в форму поиска.
    deck,_=open_link(own)
    pause=deck+' .deck-main[aria-label="Пауза"]'
    if shown(pause):
        tap(pause)
    form=deck+" [data-video-publish]"
    tap(form+" summary")
    see(form+" [data-video-alias]")
    put(form+" [data-video-alias]","Канал "+node)
    put(form+" [data-video-description]","Премьера "+own[-8:])
    put(form+" fieldset select","science")
    put(form+" [data-film-cast]","Ирина Лесная, Артём Север")
    see(form+" [data-allow-stills]")
    assert not b.panel("return win.document.querySelector(args[0]).checked",form+" [data-allow-stills]")
    tap(form+" [data-allow-stills]")
    see(form+" [data-allow-stills]:checked")
    see(form+' [data-frame-choice="0"][aria-pressed="true"]')
    assert b.panel("return win.document.querySelector(args[0]).width",form+" canvas.vc-poster")==256
    emit("progress",phase="automatic-poster",paired=0)
    tap(form+" [data-prepare-poster]")
    see(form+" [data-poster-prepared]")
    assert "320 × 180" in b.panel("return win.document.querySelector(args[0]).innerText",form+" [data-poster-prepared]")
    artwork(form,True)
    see(form+" [data-prepare-poster]:enabled")
    tap(form+" [data-prepare-poster]")
    see(form+" [data-poster-prepared]")
    assert "1920 × 1080" in b.panel("return win.document.querySelector(args[0]).innerText",form+" [data-poster-prepared]")
    put(form+" [data-preview-at]","7")
    emit("progress",phase="poster-prepared",paired=0)
    tap(form+" [data-video-submit]:enabled")
    see(form+" [role=status]")
    assert b.panel("return win.document.querySelector(args[0]).innerText.startsWith('Выпуск подписан')",form+" [role=status]")
    tap(form+" summary")
    tap("[data-video-close]")
    tap('[data-video-tab="Мои выпуски"]')
    editor="[data-channel-art]"
    tap(editor+" summary")
    put(editor+" textarea","Видео "+own[-8:])
    put(editor+" select",own)
    artwork(editor)
    tap(editor+" .vh-primary:enabled")
    see(editor+" [role=status]")
    assert b.panel("return win.document.querySelector(args[0]).innerText.startsWith('Оформление подписано')",editor+" [role=status]")
    route("explore")
    tap('[data-tr-tab="network"]')
    if not shown("[data-network-settings]"):
        tap(".ds-count button")
    discussion="[data-network-settings] .so-consent input"
    tap(discussion+":enabled")
    see(discussion+":checked")
    select='[data-network-settings] select[aria-label="Устройство для каталога"]'
    see(select)
    peers=b.panel("return Array.from(win.document.querySelector(args[0]).options,o=>o.value).filter(Boolean)",select)
    assert len(set(peers))==len(peers)==2
    retries=0
    emit("progress",phase="sign-channel",paired=0)
    for p in peers:
        see(select+":enabled")
        put(select,p)
        for attempt in range(3):
            tap("[data-network-settings]>div:first-child .tr-choices button:first-child:enabled")
            consent="[data-network-settings]>div:first-child .tr-choices .tr-play:enabled"
            see(consent)
            assert b.panel("return win.document.querySelector(args[0]).value===args[1]",select,p)
            assert b.panel("return win.document.querySelector(args[0]).textContent",consent)=="Разрешить обмен"
            if profile=="anon":
                mail["action"]("directory",{},selector=consent)
            else:
                tap(consent)
            step("catalog-consent")
            def status():
                return b.panel("""
                    const el=win.document.querySelector(args[0]);
                    if(!el||el.disabled||el.value!==args[1])return "";
                    if(el.selectedOptions[0]?.textContent.startsWith('✓'))return "ok";
                    const note=win.document.querySelector('[data-network-settings]>p[role=status]')?.textContent;
                    return note?.startsWith('Каталог изменился')?'stale':note?.startsWith('Изменения не подтверждены')?'error':'';
                """,select,p)
            wait(status,"catalog-consent",55)
            result=status()
            if result=="ok":break
            # Reconfirm only a stale preview, never a denial or a different device.
            assert result=="stale" and attempt<2
            retries+=1
    emit("channelReady",paired=len(peers))
    assert receive()=={"op":"watch"}
    check_remote(cid)
    tap('[data-video-tab="Фильмы"]')
    entry='[data-video-entry="'+cid+'"]'
    since=time.monotonic()
    see(entry+" .vc-synopsis",200)
    assert b.panel("return win.document.querySelector(args[0]).textContent",entry+" .vc-synopsis")=="Премьера "+cid[-8:]
    delay=round((time.monotonic()-since)*1000)
    see(entry+" canvas.vc-poster")
    assert b.panel("return win.document.querySelector(args[0]).width",entry+" canvas.vc-poster")==256
    tap('[data-video-tab="Премьеры"]')
    tap('[data-premiere="'+cid+'"]')
    detail='[data-premiere-page="'+cid+'"]'
    see(detail+' time')
    see(detail+' [data-video-open]')
    see(detail+' [data-film-credits]')
    assert b.panel("return Array.from(win.document.querySelectorAll(args[0]),n=>n.textContent)",detail+" [data-film-credits] bdi")==["Ирина Лесная","Артём Север"]
    tap(detail+' button[aria-label="Следующий кадр"]')
    see(detail+' [data-film-image="1"] canvas[width="80"]')
    tap(detail+' button[aria-label="Обложка"]')
    see(detail+' [data-film-image="0"] canvas[width="256"]')
    tap(detail+" [data-actor]")
    see("[data-actor-film]")
    assert b.panel("return win.document.querySelector('[data-actor-page] h1').innerText")=="Ирина Лесная"
    tap("[data-actor-page] > .vc-name")
    see(detail)
    emit("progress",phase="actor-page",paired=2)
    tap(detail+" [data-collect]")
    put(detail+" [data-collection-title]","Кино "+node)
    tap(detail+" [data-create-collection]:enabled")
    see(detail+' [data-in-collection][aria-pressed=true]')
    tap(detail+' [data-rate="5"]')
    put(detail+' textarea[aria-label="Моя рецензия"]',"Отличный кадр "+cid[-8:])
    tap(detail+" [data-save-opinion]:enabled")
    see(detail+" [data-share-review]")
    assert not shown(detail+' [data-film-review="mine"]')
    tap(detail+" [data-share-review]")
    put(detail+' input[aria-label="Подпись рецензии"]',"Зритель "+node)
    tap(detail+" [data-publish-review]:enabled")
    see(detail+' [data-film-review="mine"]')
    emit("progress",phase="shared-review",paired=2)
    assert b.panel("return win.document.querySelector(args[0]).textContent",detail+" p")=="Премьера "+cid[-8:]
    tap('[data-video-tab="Календарь"]')
    see("[data-calendar]")
    item='[data-calendar-film="'+cid+'"]'
    if not shown(item):
        tap('[data-calendar] [aria-label="Предыдущий месяц"]')
    tap(item)
    see(detail+' [data-rate="5"][aria-pressed=true]')
    emit("progress",phase="calendar",paired=2)
    tap('[data-video-tab="Жанры"]')
    see('[data-genre-collection="science"] '+entry)
    tap(entry+" [data-video-later]")
    see(entry+' [data-video-later][aria-pressed=true]')
    tap(entry+" .vc-name")
    see(".vc-studio .vc-banner canvas",200)
    art_ms=round((time.monotonic()-since)*1000)
    see("[data-channel-featured]")
    assert b.panel("return win.document.querySelector('.vc-studio p').textContent")=="Видео "+cid[-8:]
    assert b.panel("return win.document.querySelector('[data-channel-featured] p').textContent")=="Премьера "+cid[-8:]
    assert b.panel("return win.document.querySelector('.vc-studio .vc-banner canvas').width")==200
    tap('.vc-studio .so-author[aria-pressed=false]')
    see('.vc-studio .so-author[aria-pressed=true]')
    tap('[data-video-tab="Подписки"]')
    tap('[data-feed-unread]')
    see(entry)
    tap(entry+" [data-feed-premiere]")
    see(detail+' time')
    tap(detail+" [data-full-poster]")
    def poster_ready():
        return b.panel("""const d=win.document.querySelector('.cf-screen');
          const img=d?.querySelector('img');
          return img?.naturalWidth===1920&&img.naturalHeight===1080?'ok':d?.querySelector('[role=alert]')?'error':'';""")
    wait(poster_ready,"poster received",85)
    assert poster_ready()=="ok"
    tap(".cf-screen-title button")
    emit("progress",phase="poster-received",paired=2)
    tap(detail+" [data-excerpt]")
    wait(lambda:b.panel("""const d=win.document.querySelector('[data-excerpt-start]');
      return d?.dataset.excerptStart==='7'&&Number(d.dataset.excerptAt)>9;"""),"preview moving",75)
    wait(lambda:not shown(".cf-screen"),"preview finished",35)
    emit("progress",phase="excerpt-finished",paired=2)
    tap(detail+" > .vc-name")
    tap('[data-feed-read]:enabled')
    see('[data-feed-read]:disabled')
    tap('.vc-sections button:first-child')
    see(entry)
    emit("progress",phase="channel-received",paired=len(peers),banner=True,poster=True,featured=True,later=True,
         premiere=True,genre=True,feed=True,coverWidth=256,bannerWidth=200)
    tap('[data-video-tab="Для вас"]')
    see('[data-cinema-home]')
    hero='[data-cinema-home="'+cid+'"]'
    if not shown(hero):
        tap('[data-feature-choice="'+cid+'"]')
    see(hero+' .vh-backdrop canvas')
    emit("progress",phase="cinema-cover",paired=len(peers),fromFrames=True)
    started=time.monotonic()
    tap(hero+" [data-feature-play]")
    deck='[data-video-player="'+cid+'"]'
    see(deck,120)
    return deck,started,delay,art_ms,retries


def watch_video(cid,hz,own=None):
    if own:
        deck,started,channel_ms,art_ms,retries=channel_exchange(own,cid)
    else:
        deck,started=open_remote(cid)
        channel_ms=art_ms=retries=None
    start_if_paused()
    def state():
        return b.panel("""
          const d=win.document.querySelector(args[0]);
          return [Number(d?.querySelector('.deck-meter input')?.value)||0,
                  Number(d?.querySelector('[data-playing-height]')?.dataset.playingHeight)||0];
        """,deck)
    wait(lambda:state()[0]>=2,"video start",120)
    step("video-output")
    start_ms=round((time.monotonic()-started)*1000)
    seen=0
    worst=0
    with capture("movie-pcm") as target:
        last=time.monotonic()
        at,height=state()
        assert height==180
        while at<177:
            time.sleep(.35)
            position,height=state()
            if position>at:
                assert height==180 and position-at<8
                seen+=1
                now=time.monotonic()
                worst=max(worst,now-last)
                last=now
                at=position
            if time.monotonic()-last>85 or time.monotonic()-started>550:
                raise RuntimeError("video stopped at "+str(at))
    frames=tones(target)
    heard=sum(abs(v-hz)<=15 for v in frames)
    assert heard>1600 and seen>100
    incoming,outgoing=traffic()
    assert incoming>1024**2
    step("save-video")
    btn=deck+" .aw-download button"
    see(btn+":enabled")
    tap(btn)
    step("saving")
    def saved_video():
        done,label,note=b.panel("""
          const el=win.document.querySelector(args[0]);
          return [el?.disabled,el?.textContent?.slice(0,100),el?.parentElement.querySelector("small")?.innerText?.slice(0,140)];
        """,btn)
        if not done and note:
            raise RuntimeError(note)
        if not done and label=="Скачать на устройство" and time.monotonic()-pressed>6:
            raise RuntimeError("download control did not start")
        return done
    pressed=time.monotonic()
    wait(saved_video,"video copy",160)
    assert b.panel("return win.document.querySelector(args[0]).textContent",btn)=="Доступно офлайн"
    emit("played",channelMs=channel_ms,artMs=art_ms,consentRefreshes=retries,ms=start_ms,until=at,seen=seen,maxStepMs=round(worst*1000),height=height,
         liveAudio=silence(frames),silentWindowsMs=[i*100 for i,v in enumerate(frames) if not v][:30],
         signalMs=heard*100,incoming=incoming,outgoing=outgoing)


def next_episode(own,received):
    # Only the synthetic films on the isolated lab accounts. Wait for all three
    # downloads before changing the signed edition a neighbour is watching.
    step("episode-setup")
    if shown("[data-video-close]"):
        tap("[data-video-close]")
    tap('[data-video-tab="Для вас"]')
    see("[data-cinema-home]")
    # Each participant has only played their own clip and the preceding
    # publisher. A third, unseen release shares the genre of the watched one.
    see("[data-history-pick]",100)
    assert not shown('[data-history-pick="'+received+'"]')
    wait(lambda:b.panel("return Array.from(win.document.querySelectorAll('.vh-strip small')).some(e=>e.textContent==='По вашим оценкам')"),"taste picks",45)
    emit("progress",phase="rating-picks",paired=2)
    tap(".vc-options summary")
    personal=".vc-options > label:not(.vc-auto) input"
    assert b.panel("return win.document.querySelector(args[0]).parentElement.textContent.includes('Персональные рекомендации')",personal)
    tap(personal)
    wait(lambda:not shown("[data-history-pick]"),"recommendations off",20)
    assert not b.panel("return Array.from(win.document.querySelectorAll('.vh-strip small')).some(e=>e.textContent==='По вашим оценкам')")
    tap(personal)
    see("[data-history-pick]")
    tap(".vc-options summary")
    tap('[data-film-info="'+received+'"]')
    see('[data-film-page="'+received+'"] [data-similar-film]')
    tap('[data-similar-film]')
    see('[data-film-page]:not([data-film-page="'+received+'"])')
    tap(".cf-film > .vc-name")
    see('[data-film-page="'+received+'"]')
    tap(".cf-film > .vc-name")
    tap('[data-video-tab="Премьеры"]')
    tap('[data-premiere="'+own+'"]')
    review='[data-film-page="'+own+'"] [data-film-review="peer"]'
    see(review,130)
    assert b.panel("return win.document.querySelector(args[0]).innerText",review+" p")=="Отличный кадр "+own[-8:]
    assert b.panel("return win.document.querySelector(args[0]).textContent",review+" strong").endswith("5/5")
    assert b.panel("return win.document.querySelectorAll(args[0]).length",review)==1
    emit("progress",phase="received-review",paired=2)
    name="Экспедиция "+node
    for i,cid in enumerate([received,own],1):
        if shown("[data-video-close]"):
            tap("[data-video-close]")
        deck,_=open_link(cid)
        form=deck+" [data-video-publish]"
        tap(form+" summary")
        put(form+" [data-video-alias]","Канал "+node)
        tap(form+" fieldset .vc-check input")
        see(form+" .vc-episode")
        put(form+" .vc-episode input[maxlength]",name)
        put(form+' .vc-episode input[max="999"]',str(i))
        tap(form+" [data-video-submit]:enabled")
        see(form+" [role=status]")
        assert b.panel("return win.document.querySelector(args[0]).innerText.startsWith('Выпуск подписан')",form+" [role=status]")
        tap("[data-video-close]")
        if i==1:
            tap('[data-video-tab="Сериалы"]')
            previous="node"+str((int(node[-1])+1)%3+1)
            put('.vh-page input[type="search"]',"Экспедиция "+previous)
            see('[data-video-series] [data-film-info]',180)
            assert b.panel("return win.document.querySelector('[data-video-series] h2').textContent")=="Экспедиция "+previous
            tap('[data-video-series] [data-film-info]')
            tap('[data-favourite-show][aria-pressed=false]')
            see('[data-favourite-show][aria-pressed=true]')
            assert not shown("[data-episode-count]")
            emit("watchingSeries",publisher=previous)
            assert receive()=={"op":"second"}
    see("[data-episode-count]",180)
    tap('[data-video-tab="Новые серии"]')
    alert='[data-episode-alert="'+received+'"]'
    see(alert)
    assert b.panel("return win.document.querySelectorAll('[data-episode-alert]').length")==1
    tap(alert+" .vh-open")
    see('[data-film-page="'+received+'"]')
    assert b.panel("return win.document.querySelector('.vc-bill h1').textContent")=="Экспедиция "+previous
    wait(lambda:not shown("[data-episode-count]"),"ack episode",20)
    tap('[data-video-tab="Сериалы"]')
    put('.vh-page input[type="search"]',name)
    entry='[data-video-series] [data-video-open="'+received+'"]'
    see(entry)
    see('[data-video-series] [data-video-open="'+own+'"]')
    assert b.panel("return win.document.querySelectorAll(args[0]).length===1",entry)
    tap('[data-video-series] [data-film-info="'+received+'"]')
    see('[data-film-seasons] [data-film-episode="'+own+'"]')
    tap('[data-film-episode="'+own+'"]')
    see('[data-film-page="'+own+'"]')
    tap(".cf-film > .vc-name")
    tap(".cf-film > .vc-name")
    see(entry)
    auto=".vc-auto input"
    see(auto)
    assert b.panel("return win.document.querySelector(args[0]).checked",auto)==(profile=="fast")
    if profile!="fast":
        tap(auto)
        see(auto+":checked")
    tap(entry)
    meter='[data-video-player="'+received+'"] .deck-meter input'
    see(meter,60)
    start_if_paused()
    wait(lambda:b.panel("return Number(win.document.querySelector(args[0])?.max)>177",meter),"first duration",30)
    b.panel("""
        const el=win.document.querySelector(args[0]);
        Object.getOwnPropertyDescriptor(content.HTMLInputElement.prototype,"value").set.call(el,"176");
        el.dispatchEvent(new content.Event("input",Cu.cloneInto({bubbles:true},content)));
    """,meter)
    see("[data-next-episode]",35)
    start=time.monotonic()
    second='[data-video-player="'+own+'"]'
    see(second,70)
    wait(lambda:b.panel("""
        const d=win.document.querySelector(args[0]);
        return Number(d?.querySelector('.deck-meter input')?.value)>=2 &&
          Number(d?.querySelector('[data-playing-height]')?.dataset.playingHeight)===180;
    """,second),"second moving",35)
    tap("[data-video-close]")
    emit("nextEpisode",reviewReceived=True,episodeAlert=True,seriesPublisher=previous,automatic=True,cinemaHome=True,coverWidth=256,posterWidth=1920,filmography=True,excerpt=True,cast=True,preview=True,seriesPage=True,similar=True,historyToggle=True,automaticPoster=True,elapsedMs=round((time.monotonic()-start)*1000),height=180)


def download(cid):
    deck,started=open_remote(cid)
    btn = deck+" .aw-download button"
    see(btn)
    assert b.panel("return !win.document.querySelector(args[0]).disabled", btn)
    tap(btn)
    step("saving")
    def saved():
        if shown(".aw-download small") and not shown(".aw-download button:disabled"):
            note=diagnostic()
            if "Доступно без сети" not in note:
                raise RuntimeError(note)
        return b.panel("""
            const e=win.document.querySelector(args[0]);
            return e?.disabled&&e.textContent==="Доступно офлайн";
        """, btn)
    wait(saved, "saved", 55)
    elapsed=round(1000*(time.monotonic()-started))
    step("traffic")
    wait(lambda:min(traffic())>5000, "peer traffic", 45)
    incoming,outgoing=traffic()
    emit("saved",ms=elapsed,incoming=incoming,outgoing=outgoing)


@contextmanager
def capture(name):
    assert os.environ["PULSE_SERVER"].endswith("/pa/socket") and os.environ["PULSE_SINK"]=="speakers"
    target = folder/name
    with target.open("xb") as f:
        proc=subprocess.Popen(["parec","--device=speakers.monitor","--latency-msec=40","--raw","--format=s16le","--channels=1","--rate=16000"],stdout=f,stderr=subprocess.DEVNULL)
        try:
            yield target
        finally:
            proc.terminate()
            proc.wait(timeout=6)


def tones(target):
    pcm = array.array("h",target.read_bytes())
    # Периоды на реальном выходе PulseAudio, без учёта тишины и краёв затухания.
    frames=[]
    for i in range(0,len(pcm)-1599,1600):
        xs=pcm[i:i+1600]
        if sum(v*v for v in xs)>1600*100**2:
            frames.append(10*sum(a<=0<c for a,c in zip(xs,xs[1:])))
        else:
            frames.append(0)
    return frames


def start_if_paused():
    # A slow first segment can finish between testing the label and clicking it.
    selector='.deck-main[aria-label="Воспроизвести"]'
    if shown(selector):
        deadline=time.monotonic()+(15 if mode=="online" else 2)
        while time.monotonic()<deadline and shown(selector):
            time.sleep(.35)
        if shown(selector):
            try:
                tap(selector)
            except RuntimeError:
                if not shown('.deck-main[aria-label="Пауза"]'):
                    raise


def silence(frames):
    # Include the time BETWEEN interruptions. A good window can hide a later stall.
    longest = total = run = 0
    for tone in frames:
        if tone:
            run = 0
        else:
            run += 100
            total += 100
            longest = max(longest, run)
    return dict(observedMs=len(frames)*100,silentMs=total,longestSilenceMs=longest)


def import_album(roots):
    for cid in roots:
        check_remote(cid)
    tap('[data-video-tab="Плейлисты"]')
    tap(".aw-share summary")
    # Transfer the public playlist descriptor only. No media or account state in the fixture.
    payload={"name":"Дорога","genre":"","tracks":[[cid,"Трек "+str(i+1)] for i,cid in enumerate(roots)]}
    encoded=base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    put(".aw-share textarea","altwave:1.u"+encoded)
    tap(".aw-share textarea + button:enabled")
    see(".aw-share ol li:nth-child(3)")
    tap(".aw-share ol + button:enabled")


def assemble(roots):
    for i,cid in enumerate(roots):
        emit("progress",phase="opening track",paired=i+1)
        deck,_=open_remote(cid)
        tap(deck+" .ms-add summary")
        if not i:
            put(deck+" .ms-add input","Дорога")
            tap(deck+" .ms-add form button:enabled")
        else:
            tap(deck+" .ms-add button[aria-pressed=false]")
        see(deck+" .ms-add button[aria-pressed=true]")
        tap("[data-video-close]")
    tap('[data-video-tab="Плейлисты"]')


def download_album(roots,hz,shared=False):
    assert len(set(roots))==len(roots)==3
    (import_album if shared else assemble)(roots)
    btn=".ms-library .aw-download button"
    see(btn)
    tap("[data-download-center]")
    field="dialog[open] [data-queue-limit]:enabled"
    see(field)
    put(field,"64")
    tap("[data-queue-apply]:enabled")
    wait(lambda:not shown("[data-queue-apply]"),"rate limit",15)
    tap('[aria-label="Закрыть загрузки"]')
    tap(".ms-library .vh-primary")
    see('[data-video-player="'+roots[0]+'"]',120)
    time.sleep(1.2)
    start_if_paused()
    def position():
        return b.panel("return Number(win.document.querySelector('.deck-meter input')?.value)||0;")
    wait(lambda:position()>=2,"online audio",45)
    tap('[aria-label="Свернуть плеер"]')
    see('[data-media-mode="mini"]')
    emit("listening")
    assert receive()=={"op":"download"}
    started=time.monotonic()
    tap(btn)
    step("saving")
    partial=[]
    retry=False
    live=position()
    def saved():
        nonlocal retry,live
        label=b.panel("return win.document.querySelector(args[0])?.textContent||'';",btn)
        if "КиБ" in label and len(partial)<(2 if soak else 1) and f"{len(partial)+1} из 3" in label:
            partial.append(time.monotonic())
            emit("partial",track=len(partial))
        if "прервалась" in label or "Ждём сеть" in label:
            retry=True
        if label=="Доступно офлайн":
            return True
        if shown(".ms-library .aw-download small"):
            raise RuntimeError(diagnostic())
        live=max(live,position())
        return False
    with capture("live-pcm") as target:
        recording=time.monotonic()
        wait(saved,"save album",330)
    assert len(partial)==(2 if soak else 1) and time.monotonic()-partial[-1]>=16 and live>17
    frames=tones(target)
    windows=[]
    for stamp in partial:
        # Measure actual output around each interruption, including link recovery.
        start=max(0,round((stamp-recording)*10)-10)
        window=frames[start:start+220]
        heard=[i for i,v in enumerate(window) if any(abs(v-hz-40*j)<=15 for j in range(3))]
        if len(window)<165 or len(heard)<.90*len(window):
            raise RuntimeError("live signal "+str((len(heard),len(window))))
        gap=max(b-a-1 for a,b in zip([-1]+heard,heard+[len(window)]))
        windows.append(dict(windowMs=len(window)*100,signalMs=len(heard)*100,longestGapMs=gap*100))
    incoming,outgoing=traffic()
    assert min(incoming,outgoing)>1024**2
    emit("saved",ms=round(1000*(time.monotonic()-started)),incoming=incoming,
         outgoing=outgoing,retryVisible=retry,liveMs=round(live*1000),
         liveWindows=windows,liveAudio=silence(frames))


def play(cid, hz, channels=False):
    assert socket.if_nameindex()==[(1,"lo")]
    media_section()
    if channels:
        tap('[data-video-tab="Коллекции"]')
        see("[data-collection]")
        assert "Кино "+node in b.panel("return win.document.querySelector('[data-collection]').textContent")
        tap("[data-collection]")
        personal='[data-personal-film="'+cid+'"]'
        see(personal)
        assert b.panel("return win.document.querySelector(args[0]).innerText",personal+" p")=="Отличный кадр "+cid[-8:]
        tap('[data-video-tab="Новые серии"]')
        see(".fj-sub")
        assert not shown("[data-episode-count]") and not shown("[data-episode-alert]")
        tap('[data-video-tab="Посмотреть позже"]')
        see('[data-video-later="'+cid+'"][aria-pressed=true]')
        see('[data-video-open="'+cid+'"]')
    tap('[data-video-tab="Офлайн"]')
    if cinema:
        ready='[data-video-copy="ready"]'
        see(ready)
        assert b.panel("return win.document.querySelectorAll(args[0]).length===1",ready)
        tap(ready+" .vh-open")
        deck='[data-video-player="'+cid+'"]'
        see(deck)
        start_if_paused()
        def position():
            return b.panel("""
                const d=win.document.querySelector(args[0]);
                return [Number(d?.querySelector('.deck-meter input')?.value)||0,
                        Number(d?.querySelector('[data-playing-height]')?.dataset.playingHeight)||0];
            """,deck)
        wait(lambda:position()[1]==180,"offline video",25)
        # A controlled range may reset to the old value while the decoder seeks.
        # Check the position acknowledged by the player, not the input event itself.
        b.panel("""
            const el=win.document.querySelector(args[0]);
            Object.getOwnPropertyDescriptor(content.HTMLInputElement.prototype,"value").set.call(el,"70");
            el.dispatchEvent(new content.Event("input",Cu.cloneInto({bubbles:true},content)));
            return true;
        """,deck+" .deck-meter input")
        wait(lambda:70<=position()[0]<80,"offline seek",20)
        start_if_paused()
        start=position()[0]
        with capture("offline-video-pcm") as target:
            wait(lambda:position()[0]>=start+10,"offline playback",30)
        frames=tones(target)
        matches=sum(abs(v-hz)<=15 for v in frames)
        assert matches>=80 and matches>=len(frames)*.85
        emit("played",signalMs=100*matches,hz=hz,loopbackOnly=True,position=position()[0],height=position()[1])
        return
    see(".aw-offrow")
    assert b.panel("return win.document.querySelectorAll('.aw-offrow').length===args[0]",3 if album else 1)
    if album:
        tap('[data-video-tab="Плейлисты"]')
        see(".ms-library .aw-download button:disabled")
    step("pcm")
    with capture("signal") as target:
        tap(".ms-library .vh-primary" if album else ".aw-authors .vh-primary")
        deck = '[data-video-player="'+(cid[0] if album else cid)+'"]'
        see(deck)
        step("audio")
        time.sleep(1.2)
        start_if_paused()
        if soak:
            tap('[aria-label="Повтор списка"][aria-pressed=false]')
            see('[aria-label="Повтор списка"][aria-pressed=true]')
        for i,root in enumerate(cid*2 if soak else cid if album else [cid]):
            if i:
                see('[data-video-player="'+root+'"]',30)
                emit("progress",phase="next track",paired=i+1)
            step("audio")
            wait(lambda:b.panel("return Number(win.document.querySelector('.deck-meter input')?.value)>=args[0];",94 if album else 5.4),
                 "playback position",135 if album else 20)
        time.sleep(1.2)
    frames=tones(target)
    if album:
        counts=[sum(abs(v-hz-40*i)<=15 for v in frames) for i in range(3)]
        if min(counts)<860*(2 if soak else 1):
            raise RuntimeError("PCM "+str(counts))
        emit("played", signalMs=100*sum(counts), offlineAudio=silence(frames), cycles=2 if soak else 1, trackMs=[c*100 for c in counts], hz=hz, loopbackOnly=True)
        return
    frames=[v for v in frames if v]
    matches=sum(abs(v-hz)<=15 for v in frames)
    if matches<48 or matches<len(frames)*.85:
        raise RuntimeError("PCM "+str((matches,len(frames))))
    emit("played", signalMs=100*matches, hz=hz, loopbackOnly=True)


def main():
    global b
    key = folder/"fixture"
    offline = mode=="offline"
    if offline:
        assert socket.if_nameindex()==[(1,"lo")] and not Path("/run/tor/socks").exists()
    else:
        with key.open("x") as f:
            f.write(secrets.token_urlsafe(27))
    pwd = key.read_text()
    sound = folder/mode
    sound.mkdir(mode=0o700)
    env = mail["action"].__globals__
    env["password"] = pwd
    with ws["sound"](sound):
        if not offline:
            with ws["session"](folder, headless=False,require_tor_status=False,startup_timeout=120) as b:
                route("profile")
                see('[data-identity-state=absent]')
                if profile=="fast":
                    tap(".an-profile-options button:last-child")
                    see('[data-identity-profile=fast][data-identity-state=absent]')
                    peers = register_fast(pwd)
                else:
                    peers = prepare(pwd)
        step("start-client")
        with ws["session"](folder, headless=False,require_tor_status=False,startup_timeout=120) as b:
            env["browser"]=b
            login(pwd)
            if offline:
                play(**receive())
            else:
                connect(peers)
                emit("ready")
                for i in range(3 if album else 1):
                    own=publish(i)
                request=receive()
                if cinema:
                    watch_video(request["cid"],request["hz"],own if request.get("channels") else None)
                    if request.get("channels"):
                        assert receive()=={"op":"episodes"}
                        next_episode(own,request["cid"])
                elif album:
                    download_album(request["cid"],request["hz"],request["shared"])
                else:
                    download(request["cid"])
                assert receive()=={"op":"close"}
            step("lock")
            mail["lock"]()
    emit("closed")


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        frames = [f.lineno for f in traceback.extract_tb(exc.__traceback__)]
        details = str(exc)[:155] if isinstance(exc,RuntimeError) and (stage in ("saving","audio") or stage.startswith("[data-video-player") or str(exc).startswith("hit ")) else ""
        try:
            details=b.panel("""return [...win.document.querySelectorAll('.aw-download small,.vh-page [role=alert],.tc-film [role=alert]')].map(e=>e.innerText).join(' ').slice(0,170)""")
        except Exception:
            pass
        emit("failed",stage=stage,kind=type(exc).__name__,lines=frames,details=details,phase=mail["action"].__globals__["phase"])
        sys.exit(1)
