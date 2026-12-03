"""Живой QA: штатные режимы, публичный PCM, два настоящих Pulse monitor."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import stat
import subprocess
import time

HERE = Path(__file__).resolve().parent
PRESETS = ('off', 'balanced', 'strong')
NAMES = ('noise-received.pcm', 'noise-microphone.pcm')
MAX_PCM = 64 * 1024 * 1024
PAIR_SECONDS = 80


def require(value, message):
    if not value:
        raise ValueError(message)


def checked_file(path, maximum, uid=None):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and not path.is_symlink() and info.st_nlink == 1
        and (uid is None or info.st_uid == uid) and 0 < info.st_size <= maximum,
        'Private PCM ownership or size differs')
    return info


def private_pcm(path):
    """Create the recorder/export inode private before any child can use it."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o600,
                'New PCM inode must be owned and mode0600')
        return os.fdopen(fd, 'wb')
    except BaseException:
        os.close(fd)
        raise


def stop_owned(processes):
    errors = []
    for proc in reversed(processes):
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)
                    errors.append('forced-kill')
        except (OSError, subprocess.SubprocessError):
            errors.append('child-cleanup')
    require(not errors, 'Owned noise child cleanup incomplete')
    processes.clear()


def extend_probe(base):
    class NoiseProbe(base):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.noise_players, self.noise_recorders = [], []
            self.noise_marks, self.noise_phases = {}, []
            self.noise_started = False
            self.noise_play_started = None
            self.noise_stopped = False

        def stop(self):
            failures = []
            for processes in (self.noise_players, self.noise_recorders):
                try:
                    stop_owned(processes)
                except Exception:
                    failures.append('noise-child')
            try:
                super().stop()
            except Exception:
                failures.append('legacy-child')
            self.noise_stopped = not failures
            require(not failures, 'Noise capture cleanup incomplete')

        def mark(self, key):
            require(key not in self.noise_marks and len(self.noise_marks) < 14, 'Duplicate noise boundary')
            row = {name: (self.root / name).stat().st_size // 2 * 2 for name in NAMES}
            require(all(0 <= value <= MAX_PCM for value in row.values()), 'PCM boundary exceeds quota')
            self.noise_marks[key] = row
            return row

        def select_preset(self, preset):
            require(preset in PRESETS, 'Unknown native preset')
            panel = self.ui.b.panel
            selector = '.air-media-tools select:has(option[value="off"])'
            self.ui.dismiss_tips()
            index = panel('const el=win.document.querySelector(args[0]); return el && !el.disabled ? [...el.options].findIndex(x=>x.value===args[1]) : -1;', selector, preset)
            require(type(index) is int and 0 <= index <= 4, 'Preset option unavailable')
            self.ui.b.script(self.media['workspace']['WINDOW'] + 'w.focus();b.focus();')
            focused = panel('const el=win.document.querySelector(args[0]); if(!el || el.disabled || !el.getClientRects().length)return false; el.scrollIntoView({block:"center"});el.focus();return win.document.activeElement===el;', selector)
            require(focused is True, 'Preset focus failed')
            subprocess.run(['xdotool', 'key', '--clearmodifiers', '--delay', '120', 'Home'] + ['Down'] * index,
                           check=True, timeout=5)
            deadline = time.monotonic() + 4
            while True:
                selected = panel('const el=win.document.querySelector(args[0]);const saved=JSON.parse(win.localStorage.getItem("altnet.rtc.audio.v1.fast")||"{}");return el?.value===args[1] && saved.preset===args[1];', selector, preset)
                if selected is True:
                    break
                require(time.monotonic() < deadline, 'Preset UI readback failed')
                time.sleep(.1)
            # Подтверждение выполнения той же штатной команды, не фиктивный getter.
            ack = panel('const reply=await win.altNetVoice.air("airNoise",JSON.stringify({preset:args[0]}));return {ack:!!reply&&!reply.airError,uiPreset:win.document.querySelector(args[1])?.value};', preset, selector)
            require(ack == {'ack': True, 'uiPreset': preset}, 'Native preset acknowledgement failed')
            return {'preset': preset, 'uiReadback': True, 'nativeCommandAcknowledged': True,
                    'nativeGetterClaimed': False}

        def do(self, op, cmd):
            if op == 'av_noise_listen':
                require(not self.noise_started, 'Noise monitors already started')
                self.stop()
                # Only sinks in this already isolated Pulse fixture; never a system server.
                require(os.environ.get('PULSE_SERVER', '').startswith('unix:'), 'Private Pulse server required')
                volumes = {}
                for sink in ('mic', 'speakers'):
                    subprocess.run(['pactl', 'set-sink-volume', sink, '100%'], check=True, timeout=5)
                    subprocess.run(['pactl', 'set-sink-mute', sink, '0'], check=True, timeout=5)
                    volumes[sink] = subprocess.check_output(['pactl', 'get-sink-volume', sink], text=True, timeout=5).strip()
                    require('100%' in volumes[sink], 'Private sink level did not apply')
                for name, sink in zip(NAMES, ('speakers.monitor', 'mic.monitor')):
                    with private_pcm(self.root / name) as output:
                        self.noise_recorders.append(self.media['child'](self.stack,
                            ['parec', '--raw', '--device=' + sink, '--rate=16000', '--channels=1', '--format=s16le'], stdout=output))
                self.noise_started, self.noise_stopped = True, False
                return {'monitors': list(NAMES), 'sampleRate': 16000, 'sinkPercent': 100,
                        'privatePulse': True, 'physicalMicrophoneClaimed': False}
            if op == 'av_noise_prepare':
                index = cmd['index']
                require(type(index) is int and index == len(self.noise_phases) and 0 <= index < 6
                        and self.noise_started and not self.noise_stopped, 'Unexpected phase ordering')
                require(not self.noise_players or all(p.poll() == 0 for p in self.noise_players), 'Previous source still running')
                self.noise_players.clear()
                level, preset = index // 3, PRESETS[index % 3]
                proof = self.select_preset(preset)
                name = f'noise-source-{self.name}-{level}.pcm'
                source = HERE / 'noise-sources' / name
                manifest = json.loads((source.parent / 'noise-sources.json').read_text(encoding='utf-8'))
                row = manifest['files'][name]
                info = checked_file(source, PAIR_SECONDS * 48000 * 2, os.geteuid())
                require(info.st_size == row['bytes'] == PAIR_SECONDS * 48000 * 2 and
                    hashlib.sha256(source.read_bytes()).hexdigest() == row['sha256'], 'Prepared source differs')
                self.noise_source = source
                self.noise_play_started = None
                self.noise_phase = {'index': index, 'level': level, **proof, 'source': row,
                    'before': self.mark('before-' + str(index))}
                return self.noise_phase
            if op == 'av_noise_play':
                require(self.noise_play_started is None and self.noise_phase['index'] == cmd['index'], 'Source already started')
                with self.noise_source.open('rb') as source:
                    self.noise_players.append(self.media['child'](self.stack,
                        ['pacat', '--raw', '--device=mic', '--rate=48000', '--channels=1', '--format=s16le',
                         '--latency-msec=20', '--process-time-msec=20'], stdin=source))
                self.noise_play_started = time.monotonic()
                return True
            if op == 'av_noise_progress':
                require(self.noise_play_started is not None, 'Source has not started')
                elapsed = time.monotonic() - self.noise_play_started
                codes = [p.poll() for p in self.noise_players]
                require(all(code in (None, 0) for code in codes), 'Source playback failed')
                sizes = {name: (self.root / name).stat().st_size for name in NAMES}
                require(all(value <= MAX_PCM for value in sizes.values()), 'PCM quota exceeded')
                return {'done': elapsed >= PAIR_SECONDS + 8 and codes == [0], 'elapsedSeconds': elapsed,
                        'sourceExitCodes': codes, 'bytes': sizes}
            if op == 'av_noise_finish':
                require(cmd['index'] == len(self.noise_phases) and self.do('av_noise_progress', {})['done'], 'Incomplete source phase')
                row = {**self.noise_phase, 'after': self.mark('after-' + str(cmd['index'])), 'sourceExitCode': 0}
                self.noise_phases.append(row)
                return row
            if op == 'av_noise_stop':
                cleanup_error = None
                try:
                    self.stop()
                except Exception as exc:
                    cleanup_error = type(exc).__name__
                reaped = all(proc.poll() is not None for proc in self.noise_players + self.noise_recorders)
                require(reaped, 'Active recorders prevent stable evidence collection')
                rows = {}
                for name in NAMES:
                    path = self.root / name
                    info = checked_file(path, MAX_PCM, os.geteuid())
                    require(info.st_size % 2 == 0, 'Partial PCM sample')
                    rows[name] = {'bytes': info.st_size, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
                return {'stopped': cleanup_error is None, 'recordersReaped': True,
                        'cleanupFailureType': cleanup_error, 'files': rows, 'phases': self.noise_phases}
            if op == 'av_noise_export':
                require(self.noise_started and all(proc.poll() is not None for proc in self.noise_players + self.noise_recorders),
                        'Stop monitors before export')
                destination = Path(os.environ.get('ALTNET_QA_RESULT', 'noise-live-results.json')).resolve().parent / 'noise-live-pcm'
                require(not destination.exists(), 'Preserve prior PCM export')
                destination.mkdir(mode=0o700)
                for name in NAMES:
                    path = self.root / name
                    checked_file(path, MAX_PCM, os.geteuid())
                    with path.open('rb') as source, private_pcm(destination / name) as output:
                        shutil.copyfileobj(source, output, 1 << 20)
                return {'exported': True, 'files': list(NAMES), 'publicFixturesOnly': True}
            return super().do(op, cmd)
    return NoiseProbe
