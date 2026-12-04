"""Один отдельный настоящий звонок: 2 уровня × 3 штатных режима, без камеры."""
from pathlib import Path
import json
import os
import runpy
import sys
import time

HERE = Path(__file__).resolve().parent
PRESETS = ('off', 'balanced', 'strong')


def require(value, message):
    if not value:
        raise ValueError(message)


def new_report(role, api):
    return {'schema': 'altnet-live-rnnoise-v1', 'role': role,
        'sourceCommit': api['SOURCE'], 'archiveSha256': api['DIGEST'],
        'phases': [], 'completed': False, 'diagnosticCompleted': False,
        'passed': False, 'productAccepted': False, 'audioTraceEnabled': False,
        'cameraExecuted': False, 'outageExecuted': False, 'bandwidthLimitExecuted': False,
        'presets': list(PRESETS), 'voiceScales': [.25, .0625],
        'qualityAnalysisPending': True, 'sameAmplitudeAcrossPresets': True,
        'source': 'pinned public ALSA speech and recorded MS-SNSD keyboard',
        'physicalMicrophoneClaimed': False, 'networkOneWayLatencyClaimed': False}


def diagnostic_complete(report):
    rows = report.get('phases', [])
    return (report.get('completed') is True and len(rows) == 6 and
        [r.get('index') for r in rows] == list(range(6)) and
        [r.get('preset') for r in rows] == list(PRESETS) * 2 and
        all(r.get('sourceExitCode') == 0 and r.get('nativeCommandAcknowledged') is True
            and r.get('uiReadback') is True for r in rows) and
        report.get('noiseCapture', {}).get('stopped') is True and
        set(report.get('noiseCapture', {}).get('files', {})) == {'noise-received.pcm', 'noise-microphone.pcm'} and
        report.get('mediaCleanup', {}).get('passed') is True)


def prepare(ui, api):
    _, _, guest = api['dependencies']()
    guest['wait'](lambda: ui('airview'), lambda s: s.get('phase') == 'connected', 'active two-party audio', 120)
    require(ui('air_test_tones') is True, 'Initial unfiltered mode did not apply')
    return ui('av_noise_listen')


def finish(ui, report, api, export=False):
    try:
        report['noiseCapture'] = ui('av_noise_stop')
        if export:
            report['pcmExport'] = ui('av_noise_export')
    except Exception as exc:
        report['captureFailureType'] = type(exc).__name__
    finally:
        # Existing native inactive readback and owned media stop, unchanged.
        api['shutdown_media'](ui, report)
        report['passed'] = False
        report['diagnosticCompleted'] = diagnostic_complete(report)


def runner(ui, cfg, api):
    _, _, guest = api['dependencies']()
    report = cfg['duplex_report']
    exchange = lambda slot, value=None: guest['exchange'](cfg, slot, value)
    try:
        report['monitors'] = prepare(ui, api)
        for index in range(6):
            ui('av_noise_prepare', index=index)
            exchange('avReadyNoise' + str(index), True)
            require(exchange('avGoNoise' + str(index)) is True, 'Host phase permission missing')
            require(ui('av_noise_play', index=index) is True, 'Source start failed')
            guest['wait'](lambda: ui('av_noise_progress'), lambda s: s.get('done') is True,
                          'complete public source playback', 100)
            exchange('avDoneNoise' + str(index), True)
            require(exchange('avAckNoise' + str(index)) is True, 'Host phase receipt missing')
            report['phases'].append(ui('av_noise_finish', index=index))
            api['persist'](report)
        report['completed'] = True
    finally:
        finish(ui, report, api, export=True)
        api['persist'](report)
    require(report['diagnosticCompleted'], 'Runner PCM evidence or cleanup incomplete')
    exchange('avReceipt', True)
    report['peerDiagnosticCompleted'] = exchange('avAckfinished') is True
    exchange('avDonefinished', True)
    require(report['peerDiagnosticCompleted'], 'Host evidence incomplete')


def host(endpoint, slot, wait, mark, api):
    report = new_report('node1', api)
    endpoint.duplex_report = report
    ui = endpoint.cmd
    try:
        wait(lambda: slot('avJoined'), lambda value: value is True, 'external participant admitted', 570)
        wait(lambda: ui('airview'), lambda s: s['phase'] == 'invited', 'incoming call', 240)
        ui('airclick', selector='[data-air-action="accept"]')
        report['monitors'] = prepare(ui, api)
        for index in range(6):
            ui('av_noise_prepare', index=index)
            wait(lambda: slot('avReadyNoise' + str(index)), lambda value: value is True, 'external noise phase ready', 180)
            slot('avGoNoise' + str(index), True)
            require(ui('av_noise_play', index=index) is True, 'Source start failed')
            wait(lambda: ui('av_noise_progress'), lambda s: s.get('done') is True, 'complete host source playback', 100)
            wait(lambda: slot('avDoneNoise' + str(index)), lambda value: value is True, 'external source complete', 180)
            slot('avAckNoise' + str(index), True)
            report['phases'].append(ui('av_noise_finish', index=index))
            mark('Measured paired noise phase')
        report['completed'] = True
    except Exception as exc:
        report['failureType'] = type(exc).__name__
    finally:
        finish(ui, report, api)
    if report['diagnosticCompleted']:
        try:
            wait(lambda: slot('avReceipt'), lambda value: value is True, 'external evidence and cleanup complete', 180)
            slot('avAckfinished', True)
            wait(lambda: slot('avDonefinished'), lambda value: value is True, 'external final receipt', 100)
            report['peerDiagnosticCompleted'] = True
        except Exception as exc:
            report['failureType'] = type(exc).__name__
            report['diagnosticCompleted'] = False
    return report


def main(api):
    report = new_report('github-ubuntu', api)
    mode = sys.argv[1] if len(sys.argv) > 1 else 'call'
    try:
        cfg = json.loads(os.environ.pop('QA_TRANSFER'))
        if mode == 'install':
            api['install'](cfg)
            return
        require(mode == 'call', 'Unknown noise scenario mode')
        report['installation'] = api['verify_install']()
        cfg['duplex_report'] = report
        _, _, guest = api['dependencies']()
        with api['guest_driver_tree'](guest):
            guest['call'](cfg, lambda ui, config: runner(ui, config, api))
    except Exception as exc:
        report['failureType'] = type(exc).__name__
        raise SystemExit(1) from None
    finally:
        if mode == 'call':
            report['diagnosticCompleted'] = diagnostic_complete(report) and report.get('peerDiagnosticCompleted') is True
            report['passed'] = False
        api['persist'](report)
        if mode == 'call' and not report['diagnosticCompleted']:
            raise SystemExit(1) from None
