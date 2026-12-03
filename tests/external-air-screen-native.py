"""QA-драйвер выбранного синтетического окна. Не импортирует продукт и не меняет его.

Фактические XID/PID/argv остаются в приватном процессе; наружу уходят только
числовые счётчики и результаты проверок. Захват открывает исключительно UI.
"""
import ctypes as C
import json
import os
from pathlib import Path
import re
import select
import stat
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
CAPTURE = b'/opt/altnet-browser/Browser/altnet-linux/air_capture.py'
ALERT_CODES = {
    'Дождитесь подключения звука у всех участников.':'audio-not-ready',
    'Участник изменил карточку. Откройте вызов из проверенных контактов.':'peer-card-changed',
    'Не удалось согласовать режим HD с участниками.':'hd-negotiation-failed',
    'Во время согласования изменилось соединение с участником.':'connection-changed',
    'У участников нет общего режима HD в выбранных пределах.':'no-common-mode',
    'Некорректная дорожка Эфира.':'invalid-track',
    'Выключите обычную камеру перед включением HD.':'ordinary-camera-active',
    'Не удалось открыть дорожку. Проверьте соединение.':'track-open-failed',
    'Выбор окна отменён.':'window-cancelled',
    'Для показа экрана здесь требуется сеанс X11 с выбором источника.':'x11-required',
    'Окно не выбрано.':'window-unselected',
    'Выбор экрана отменён.':'screen-cancelled',
    'Показ остановлен. Проверьте панель звонка.':'capture-panel-stopped',
    'Источник видео недоступен. Проверьте выбранное устройство.':'capture-source-unavailable',
    'Дорожка остановлена. Проверьте связь и поддержку HD у всех участников.':'track-send-stopped',
    'Передача остановлена при потере комнаты.':'room-lost',
    'Показ остановлен при скрытии панели.':'source-hidden',
    'Декодер ждёт следующий опорный кадр.':'remote-keyframe-wait',
    'Неизвестный режим HD.':'unknown-format',
    'Недоступен вывод видео.':'video-output-unavailable',
    'Не удалось выполнить действие. Проверьте быстрый профиль и подключение к Yggdrasil.':'native-action-failed',
    'HD-захват недоступен на этом устройстве. Для камеры доступен обычный режим.':'native-hd-unavailable',
    'Захват недоступен.':'capture-unavailable',
    'Состав соединений изменился. Для продолжения включите передачу снова.':'connection-set-changed',
}
COMMANDS = frozenset(('duplex_screen_fixture_start', 'duplex_screen_fixture_stop',
    'duplex_screen_select', 'duplex_screen_stop', 'duplex_screen_consent_probe',
    'duplex_screen_component_preflight'))
STAGES = frozenset(('entry', 'owned-window', 'inactive-check', 'trusted-tap', 'picker-wait',
    'picker-choice', 'cancel-inactive', 'selector-wait', 'selected-window-click',
    'capture-proof', 'stop-state', 'stop-tap', 'stop-inactive', 'complete'))


def stage(panel, value):
    require(value in STAGES, 'Unknown diagnostic stage')
    current = getattr(panel, '_screen_command_current', None)
    if current is not None:current['stage'] = value


def stage_check(panel, key, value):
    current = getattr(panel, '_screen_command_current', None)
    if current is not None:current.setdefault('checks',{})[key] = bool(value)
    return value


def partial_state(panel):
    # Только перечислимые признаки. Не выводим текст alert, argv, адреса или пиксели.
    result = {}
    try:
        value = state(panel)
        for key in ('stagePresent', 'hasLocalLevel', 'nativeInspectionComplete', 'inactiveVerified'):
            if type(value.get(key)) is bool:result[key] = value[key]
        for key in ('startButtons', 'stopButtons', 'cameraStopButtons', 'resumeButtons', 'captureWorkers', 'pickerWorkers'):
            if type(value.get(key)) is int and 0 <= value[key] <= 1024:result[key] = value[key]
        result['stateReadComplete'] = True
    except Exception:
        result['stateReadComplete'] = False
    try:
        value = panel.b.panel("""const d=win.document,s=d.querySelector('.air-track-stage'),known=%s;
          const b=[...d.querySelectorAll('button')].filter(x=>x.textContent.trim()==='Показать экран');
          const alerts=[];let sibling=s?.nextElementSibling;
          for(let i=0;sibling&&i<8;i++,sibling=sibling.nextElementSibling){
            if(sibling.matches('p[role=alert]')){alerts.push(sibling);break;}
            if(!sibling.matches('div.air-media-tools,p[role=status],small[role=status]'))break;
          }
          return {screenStartDisabled:b.length===1?b[0].disabled:null,
            hasAlert:!!d.querySelector('[role=alert]'),documentHidden:d.hidden,
            remoteCanvasPresent:!!s?.querySelector('canvas'),
            trackAlertCodes:alerts.map(x=>{
              const text=x.textContent.trim();return Object.hasOwn(known,text)?known[text]:'unknown';})};""" % json.dumps(ALERT_CODES))
        for key in ('screenStartDisabled', 'hasAlert', 'documentHidden', 'remoteCanvasPresent'):
            if type(value.get(key)) is bool:result[key] = value[key]
        codes = value.get('trackAlertCodes')
        if type(codes) is list and len(codes)<=8 and all(type(v) is str and v in set(ALERT_CODES.values())|{'unknown'} for v in codes):
            result['trackAlertCodes'] = codes
        result['extraUiReadComplete'] = True
    except Exception:
        result['extraUiReadComplete'] = False
    record = getattr(panel, '_screen_fixture', None)
    result['fixturePresent'] = record is not None
    try:result['fixtureAlive'] = bool(record and record['process'].poll() is None)
    except Exception:result['fixtureAlive'] = False
    return result


def failure_code(exc):
    if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)):return 'timeout'
    if isinstance(exc, PermissionError):return 'permission'
    if isinstance(exc, subprocess.CalledProcessError):return 'command-failed'
    if isinstance(exc, OSError):return 'io-error'
    if isinstance(exc, RuntimeError):return 'guard-failed'
    if isinstance(exc, (ValueError, KeyError, TypeError)):return 'shape-error'
    return 'unexpected-error'


def require(value, message):
    if not value:raise RuntimeError(message)


def command(*args):
    result = subprocess.run(list(args), capture_output=True, timeout=5, check=True)
    require(len(result.stdout) <= 8192, 'Unexpected X11 reply size')
    return result.stdout.decode('utf-8', 'strict').strip()


def processes():
    """Только процессы того же uid и данного private Pulse/DISPLAY."""
    pulse = b'PULSE_SERVER=' + os.environ['PULSE_SERVER'].encode()
    display = b'DISPLAY=' + os.environ['DISPLAY'].encode()
    rows, complete = [], True
    for path in Path('/proc').glob('[0-9]*'):
        try:
            if path.stat().st_uid != os.getuid():continue
            argv = (path/'cmdline').read_bytes().split(b'\0')
            if not argv or not argv[0]:continue
            executable = Path(os.fsdecode(argv[0])).name
            if CAPTURE not in argv and executable not in ('zenity', 'xwininfo'):continue
            env = (path/'environ').read_bytes().split(b'\0')
            if pulse in env and display in env:
                rows.append({'pid': int(path.name), 'argv': argv, 'executable': executable})
        except FileNotFoundError:
            continue
        except (OSError, UnicodeError):
            complete = False
    return rows, complete


def private_scope():
    require(sys.platform.startswith('linux') and re.fullmatch(
        r'/tmp/altnet-identity-qa\.[A-Za-z0-9]{8}', str(HERE)), 'Expected owned QA root')
    info = HERE.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o700, 'Private root ownership differs')
    display, pulse = os.environ.get('DISPLAY', ''), os.environ.get('PULSE_SERVER', '')
    require(re.fullmatch(r':[0-9]+(?:\.[0-9]+)?', display), 'Nonlocal X display')
    require(pulse == 'unix:' + str(HERE/'audio/pa/socket'), 'Foreign audio namespace')
    require(stat.S_ISSOCK((HERE/'audio/pa/socket').stat().st_mode), 'Private Pulse unavailable')
    auth = Path(os.environ.get('XAUTHORITY', ''))
    info = auth.lstat()
    require(auth.is_absolute() and stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077, 'Private X authority unavailable')
    servers = 0
    for path in Path('/proc').glob('[0-9]*'):
        try:
            if path.stat().st_uid != os.getuid():continue
            argv = (path/'cmdline').read_bytes().split(b'\0')
            if not argv or Path(os.fsdecode(argv[0])).name != 'Xvfb':continue
            if display.encode() not in argv:continue
            pairs = set(zip(argv, argv[1:]))
            if (b'-auth', os.fsencode(auth)) in pairs and (b'-nolisten', b'tcp') in pairs:
                servers += 1
        except FileNotFoundError:continue
    require(servers == 1, 'Expected exactly one owned non-network Xvfb')


def fixture_start(panel):
    private_scope()
    require(not hasattr(panel, '_screen_fixture'), 'Owned fixture already exists')
    process = subprocess.Popen([sys.executable, '-IBu', str(HERE/'external-air-screen-window.py')],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    panel._screen_fixture = {'process': process, 'info': None}
    try:
        require(select.select([process.stdout], [], [], 5)[0], 'Owned window startup timeout')
        line = process.stdout.readline(2048)
        require(line.endswith(b'\n') and len(line) < 2048, 'Malformed fixture readiness')
        ready = json.loads(line)
        require(ready.get('ready') is True and ready.get('pid') == process.pid
            and type(ready.get('window')) is int and ready['window'] > 0
            and type(ready.get('rootWindow')) is int and ready['rootWindow'] > 0
            and ready['window'] != ready['rootWindow']
            and [ready.get(k) for k in ('width', 'height', 'fps')] == [1280, 720, 30],
            'Invalid owned child window')
        panel._screen_fixture['info'] = ready
        own_window(panel)
        return {'ownedWindowReady': True, 'privateXvfbVerified': True,
                'width': 1280, 'height': 720, 'sourceFps': 30}
    except BaseException:
        fixture_stop(panel)
        raise


def own_window(panel):
    record = getattr(panel, '_screen_fixture', None)
    require(record and record['info'] and record['process'].poll() is None, 'Owned fixture unavailable')
    info = record['info']
    require(command('xdotool', 'getwindowpid', str(info['window'])) == str(record['process'].pid),
            'Window ownership changed')
    return info


def fixture_stop(panel):
    record = getattr(panel, '_screen_fixture', None)
    if record is None:return {'passed': True, 'notStarted': True}
    proc, clean = record['process'], True
    try:
        if proc.stdin and not proc.stdin.closed:proc.stdin.close()
        code = proc.wait(timeout=5)
        clean = code == 0
    except (OSError, subprocess.SubprocessError):
        clean = False
        if proc.poll() is None:
            proc.terminate()
            try:proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill();proc.wait(timeout=3)
    finally:
        if proc.stdout:proc.stdout.close()
    stopped = proc.poll() is not None
    if stopped:delattr(panel, '_screen_fixture')
    return {'passed': clean and stopped, 'processStopped': stopped}


def state(panel):
    # Не вызываем airTrackPoll: он забирает кадры и меняет receive-capabilities.
    # UI-state и /proc проверяются независимо, без вмешательства в медиапоток.
    view = panel.b.panel("""const d=win.document,s=d.querySelector('.air-track-stage');
      const buttons=[...d.querySelectorAll('button')],count=t=>buttons.filter(x=>x.textContent.trim()===t).length;
      return {stagePresent:!!s,hasLocalLevel:s?.hasAttribute('data-air-level')??false,
        startButtons:count('Показать экран'),stopButtons:count('Остановить показ экрана'),
        cameraStopButtons:count('Выключить HD-камеру'),
        resumeButtons:count('Отменить восстановление HD-камеры')};""")
    rows, inspected = processes()
    view.update(nativeInspectionComplete=inspected,
                captureWorkers=sum(CAPTURE in r['argv'] for r in rows),
                pickerWorkers=sum(r['executable'] in ('zenity', 'xwininfo') for r in rows))
    view['inactiveVerified'] = bool(inspected and view['stagePresent'] and not view['hasLocalLevel']
        and view['captureWorkers'] == view['pickerWorkers'] == 0
        and view['startButtons'] == 1 and view['stopButtons'] == view['cameraStopButtons'] == view['resumeButtons'] == 0)
    return view


def wait_for(predicate, seconds, message):
    end = time.monotonic()+seconds
    while True:
        value = predicate()
        if value:return value
        require(time.monotonic() < end, message)
        time.sleep(.1)


def picker_window():
    rows, inspected = processes()
    require(inspected, 'Picker ownership inspection incomplete')
    pickers = [r for r in rows if r['executable'] == 'zenity']
    require(len(pickers) <= 1, 'Ambiguous screen picker')
    if not pickers:return None
    row = pickers[0]
    require(b'--title=' + 'Что показать участникам Эфира?'.encode() in row['argv'], 'Unexpected picker')
    found = subprocess.run(['xdotool', 'search', '--onlyvisible', '--pid', str(row['pid']),
                           '--name', '^Что показать участникам Эфира\\?$'],
                           capture_output=True, timeout=5)
    require(found.returncode in (0, 1) and len(found.stdout) <= 2048, 'Picker search failed')
    ids = found.stdout.split()
    if not ids:return None
    require(len(ids) == 1 and ids[0].isdigit(), 'Ambiguous picker window')
    return ids[0].decode('ascii')


def capture_proof(panel):
    info = own_window(panel)
    rows, inspected = processes()
    require(inspected, 'Capture ownership inspection incomplete')
    captures = [r for r in rows if CAPTURE in r['argv']]
    require(len(captures) <= 1, 'Multiple private captures')
    if not captures:return None
    argv = captures[0]['argv']; pos = argv.index(CAPTURE)
    require(stage_check(panel,'captureArgvShape',len(argv) == pos+3 and not argv[-1] and len(argv[pos+1]) < 8192), 'Unknown capture invocation')
    settings = json.loads(argv[pos+1])
    require(stage_check(panel,'captureSettingsShape',isinstance(settings, list) and len(settings) == 9), 'Capture record changed')
    checks = [stage_check(panel,'captureGeometryMatches',settings[0] == [1280,720,30]),
        stage_check(panel,'captureKindIsX11',settings[1] == 'x11grab'),
        stage_check(panel,'captureDisplayMatches',settings[2] == os.environ['DISPLAY']),
        stage_check(panel,'captureWindowMatches',isinstance(settings[3],dict) and settings[3].get('window_id') == str(info['window']))]
    require(all(checks), 'Wrong window or desktop capture')
    return {'selectedWindowVerified': True, 'desktopCapture': False, 'requestedFormat': '720p30'}


def lower_xlib():
    import runpy
    lib = runpy.run_path(str(HERE/'external-air-screen-window.py'))['xlib']()
    definitions = {
        'XRaiseWindow': (C.c_int, [C.c_void_p, C.c_ulong]),
        'XSync': (C.c_int, [C.c_void_p, C.c_int]),
        'XQueryTree': (C.c_int, [C.c_void_p, C.c_ulong, C.POINTER(C.c_ulong),
            C.POINTER(C.c_ulong), C.POINTER(C.POINTER(C.c_ulong)), C.POINTER(C.c_uint)]),
        'XFree': (C.c_int, [C.c_void_p]),
    }
    for name, (restype, argtypes) in definitions.items():
        fn = getattr(lib, name); fn.restype = restype; fn.argtypes = argtypes
    return lib


def x11_tree(lib, conn, window):
    root, parent, size = C.c_ulong(), C.c_ulong(), C.c_uint()
    children = C.POINTER(C.c_ulong)()
    try:
        require(lib.XQueryTree(conn, window, C.byref(root), C.byref(parent),
            C.byref(children), C.byref(size)) != 0, 'Window tree unavailable')
        require(size.value <= 4096 and (size.value == 0 or bool(children)), 'Unexpected window tree size')
        return root.value, parent.value, [children[i] for i in range(size.value)]
    finally:
        if children:lib.XFree(children)


def lower_owned_window(panel, *, prove=False):
    """Только своё окно в private Xvfb; стек читается без пикселей и чужих свойств."""
    require(type(prove) is bool, 'Invalid lowering proof option')
    private_scope()
    info = own_window(panel)
    window, expected_root = info['window'], info['rootWindow']
    require(type(window) is int and type(expected_root) is int and
        window > 0 and expected_root > 0 and window != expected_root, 'Invalid owned X window')
    lib = lower_xlib()
    conn = lib.XOpenDisplay(os.environ['DISPLAY'].encode())
    require(conn, 'Private X display unavailable')
    def stack():
        current, visited = window, set()
        for _ in range(16):
            require(current not in visited, 'Cyclic window hierarchy')
            visited.add(current)
            root, parent, _ = x11_tree(lib, conn, current)
            require(root == expected_root and parent, 'Foreign window hierarchy')
            if parent == expected_root:break
            current = parent
        else:raise RuntimeError('Window hierarchy too deep')
        root, parent, children = x11_tree(lib, conn, expected_root)
        require(root == expected_root and parent == 0 and current in children, 'Owned frame missing from root stack')
        return current, children
    try:
        before = None
        if prove:
            lib.XRaiseWindow(conn, window); lib.XSync(conn, 0)
            # Менеджер окон обрабатывает запрос на другом X11-соединении.
            time.sleep(.1)
            frame, children = stack()
            before = set(children[:children.index(frame)])
            require(before, 'No sibling below the raised owned window')
        lib.XLowerWindow(conn, window); lib.XSync(conn, 0)
        if prove:
            def lowered():
                frame, children = stack()
                return bool(before.intersection(children[children.index(frame)+1:]))
            wait_for(lowered, 2, 'Owned window stacking did not move downward')
        else:stack()
        require(own_window(panel)['window'] == window, 'Owned window changed during lowering')
        return {'ownedWindowVerified': True, 'lowerRequested': True,
                'stackOrderChanged': bool(prove), 'privateDisplayVerified': True}
    finally:
        lib.XCloseDisplay(conn)


def tap(panel, label):
    if hasattr(panel, '_screen_fixture'):
        lower_owned_window(panel)
    # Тот же реальный X11 tap, что использует штатный identity QA driver.
    panel.handle.__func__.__globals__['tap'](panel.b, 'button', label)


def select_window(panel, cancel):
    require(type(cancel) is bool, 'Invalid cancellation')
    stage(panel, 'owned-window')
    own_window(panel)
    stage(panel, 'inactive-check')
    before = state(panel)
    stage_check(panel,'nativeInspectionBefore',before.get('nativeInspectionComplete') is True)
    require(stage_check(panel,'inactiveBefore',before['inactiveVerified']), 'A capture is already active')
    stage(panel, 'trusted-tap')
    tap(panel, 'Показать экран')
    stage(panel, 'picker-wait')
    dialog = wait_for(picker_window, 75, 'Owned screen picker timeout')
    stage(panel, 'picker-choice')
    command('xdotool', 'windowfocus', '--sync', dialog, 'key', '--clearmodifiers',
            *(['Escape'] if cancel else ['Home', 'Return']))
    if cancel:
        stage(panel, 'cancel-inactive')
        wait_for(lambda: state(panel)['inactiveVerified'], 10, 'Cancelled picker remained active')
        return {'cancelled': True, 'captureInactive': True}
    def selecting():
        rows, complete = processes()
        require(complete, 'Incomplete selector inspection')
        selectors = [r for r in rows if r['executable'] == 'xwininfo']
        require(len(selectors) <= 1, 'Ambiguous selector')
        return bool(selectors and b'-int' in selectors[0]['argv'] and
                    os.environ['DISPLAY'].encode() in selectors[0]['argv'])
    stage(panel, 'selector-wait')
    wait_for(selecting, 5, 'Owned window selector unavailable')
    stage(panel, 'selected-window-click')
    info = own_window(panel)
    command('xdotool', 'windowraise', str(info['window']), 'mousemove', '--window',
            str(info['window']), '640', '360', 'click', '1')
    stage(panel, 'capture-proof')
    return wait_for(lambda: capture_proof(panel), 45, 'Selected capture unavailable')


def command_impl(panel, op, data):
    if op == 'duplex_screen_component_preflight':
        import runpy
        return runpy.run_path(str(HERE/'external-air-screen-preflight.py'))['run'](panel, globals())
    if op == 'duplex_screen_fixture_start':return fixture_start(panel)
    if op == 'duplex_screen_fixture_stop':return fixture_stop(panel)
    if op == 'duplex_screen_state':return state(panel)
    if op == 'duplex_screen_select':return select_window(panel, data.get('cancel', False))
    if op == 'duplex_screen_stop':
        stage(panel, 'stop-state')
        current = state(panel)
        if not current['inactiveVerified']:
            require(current['stopButtons'] == 1, 'Screen stop control unavailable')
            stage(panel, 'stop-tap')
            tap(panel, 'Остановить показ экрана')
        stage(panel, 'stop-inactive')
        wait_for(lambda: state(panel)['inactiveVerified'], 5, 'Screen did not stop')
        return True
    if op == 'duplex_screen_consent_probe':
        return panel.b.panel("""const room=(await win.altNetVoice.air('airPoll','{}')).room;
          let gestureRejected=false;
          try {await win.altNetVoice.air('airTrackOpen',JSON.stringify({room,source:'screen',
            format:'720p30',native:true,resume:false,negotiate:true,asyncOpen:true,
            spatial:true,reserveFeedback:true,encoders:['720p30']}));} catch {gestureRejected=true;}
          const snap=await win.altNetVoice.air('airTrackPoll',JSON.stringify({room,formats:[]}));
          const nativeInactive=!snap.airError&&!snap.local&&!snap.pending&&!snap.reconnecting;
          if(!gestureRejected||!nativeInactive)
            await win.altNetVoice.air('airTrackStop',JSON.stringify({room,cancelPending:true}));
          return {gestureRejected,nativeInactive};""")
    raise ValueError('Unknown screen QA command')


def handle(panel, op, data):
    if op == 'duplex_screen_diagnostic':
        return {'schema': 'altnet-screen-start-diagnostic-v1',
            'commands': list(getattr(panel, '_screen_command_log', [])),
            'firstFailure': getattr(panel, '_screen_first_failure', None),
            'currentState': partial_state(panel)}
    if op not in COMMANDS:return command_impl(panel, op, data)
    row = {'command': op, 'stage': 'entry', 'passed': False}
    if op == 'duplex_screen_select':row['cancel'] = data.get('cancel') is True
    began = time.monotonic()
    panel._screen_command_current = row
    try:
        value = command_impl(panel, op, data)
        row.update(stage='complete', passed=True)
        return value
    except Exception as exc:
        row['code'] = failure_code(exc)
        # Снимок снимается до штатного cleanup и никогда не заменяется его состоянием.
        if not hasattr(panel, '_screen_first_failure'):
            panel._screen_first_failure = {**row, 'state': partial_state(panel)}
        raise
    finally:
        row['elapsedMs'] = min(600000, max(0, round(1000*(time.monotonic()-began))))
        rows = getattr(panel, '_screen_command_log', [])
        rows.append(row)
        panel._screen_command_log = rows[-32:]
        panel._screen_command_current = None
