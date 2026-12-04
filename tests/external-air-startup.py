"""Bounded QA observation of one existing camera consent; never reopens it."""
import math
import time

STARTUP_DOM = r'''const stage=win.document.querySelector('.air-track-stage');
const text=[...win.document.querySelectorAll('p[role=status]')].map(e=>e.textContent).join(' ');
const remaining=/Осталось до ([0-9]{1,2}) с\./.exec(text);
const buttons=[...win.document.querySelectorAll('button')];
const count=t=>buttons.filter(e=>e.textContent.trim()===t).length;
const alerts=[...win.document.querySelectorAll('dialog [role=alert]')].map(e=>e.textContent).join(' ');
const known=[
 'Не удалось согласовать режим HD с участниками.',
 'Дорожка остановлена. Проверьте связь и поддержку HD у участников.',
 'Восстановление завершено. Проверьте комнату и включите прежнюю камеру вручную.',
 'Не удалось безопасно вернуть прежнюю камеру. Включите её вручную.',
 'Согласие на восстановление камеры больше не действует.',
 'Согласие на открытие камеры больше не действует.'
];
return {visible:!win.document.hidden, stagePresent:!!stage,
 encoderReady:!!stage?.hasAttribute('data-air-level'),
 startButtons:count('HD-камера'),stopButtons:count('Выключить HD-камеру'),
 cancelButtons:count('Отменить восстановление HD-камеры'),
 screenButtons:count('Остановить показ экрана'),
 remainingSeconds:remaining?Number(remaining[1]):null,
 alert:alerts?(known.findIndex(e=>alerts.includes(e))+1 || 99):0};'''

def require(value):
    if not value:raise ValueError('Invalid finite startup observation')

def checked_state(value):
    keys={'visible','stagePresent','encoderReady','startButtons','stopButtons','cancelButtons','screenButtons','remainingSeconds','alert'}
    require(type(value) is dict and set(value)==keys)
    for k in ('visible','stagePresent','encoderReady'):require(type(value[k]) is bool)
    for k in ('startButtons','stopButtons','cancelButtons','screenButtons'):require(type(value[k]) is int and 0<=value[k]<=8)
    require(value['remainingSeconds'] is None or type(value['remainingSeconds']) is int and 0<=value['remainingSeconds']<=90)
    require(type(value['alert']) is int and value['alert'] in (0,1,2,3,4,5,6,99))
    return value

class StartupFailure(RuntimeError):
    def __init__(self,report):
        super().__init__('Camera startup: '+report['outcome'])
        self.report=report

def start(ui, clock=time.monotonic, sleep=time.sleep):
    # Native first negotiation is bounded by its two TCP/TLS attempts, mask and
    # capability reads. This outer 180 s bound includes the ORIGINAL native
    # 90 s recovery deadline. Neither samples nor new UI actions renew it.
    began=clock();rows=[]
    report={'schema':'altnet-camera-startup-ui-v1','outcome':'pending','startGestures':0,
        'outerLimitSeconds':180,'observationIntervalSeconds':.5,'samples':rows,
        'nativeConsentAuthorityUnchanged':True,'extraNativePolls':0,'rawAlertsIncluded':False}
    try:
        ui('hd_camera',start=True);report['startGestures']=1
        saw_owner=False
        while True:
            state=checked_state(ui('duplex_startup_state'));elapsed=clock()-began
            require(math.isfinite(elapsed) and elapsed>=0 and len(rows)<365)
            rows.append({'seconds':round(elapsed,6),**state})
            owned=state['stopButtons']==1 or state['cancelButtons']==1
            saw_owner=saw_owner or owned
            if not state['visible'] or not state['stagePresent'] or state['screenButtons']:
                outcome='revoked-or-wrong-panel'
            elif state['alert']:
                outcome='native-or-panel-error'
            elif state['encoderReady'] and owned:
                report['outcome']='encoder-ready';return report
            elif saw_owner and not owned and state['startButtons']==1:
                outcome='consent-ended'
            elif elapsed>=180:
                outcome='bounded-observation-timeout'
            else:
                sleep(.5);continue
            report['outcome']=outcome;raise StartupFailure(report)
    except StartupFailure:raise
    except Exception:
        report['outcome']='observation-error';raise StartupFailure(report) from None
    finally:report['elapsedSeconds']=round(clock()-began,6)

def startup_trace(value, through):
    # Strictly numeric extension of the existing owned transport checkpoint.
    keys={'schema','originNs','epochNs','columns','limit','durationLimitNs','stages','errorCodes','rows',
        'dropped','expired','errors','hookTotalNs','hookMaxNs','earlyAudioTraceInitialized','rawOrIdentifyingContent'}
    require(type(value) is dict and set(value)==keys and value['schema']=='altnet-camera-startup-v1')
    require(value['columns']==11 and value['limit']==2048 and value['durationLimitNs']==900_000_000_000)
    require(value['earlyAudioTraceInitialized'] is True and value['rawOrIdentifyingContent'] is False)
    for k in ('originNs','epochNs','dropped','expired','errors','hookTotalNs','hookMaxNs'):
        require(type(value[k]) is int and 0<=value[k]<2**64)
    require(0<value['originNs']<=through and value['epochNs']>0)
    stages=['agreed-mode','query-media-stream','media-stream','query-write-format','query-read-mask',
        'query-read-spatial','query-read-reserve','query-read-playout','query-read-prism','query-read-zstd',
        'query-read-tiles','query-camera-capability','query-gather','query-cleanup','signal-stream-from-media',
        'signal-stream','signal-tcp-connect','signal-tls-connect','receive-packet','format-reply-drain',
        'socket-bind-enter','socket-bind-exit','format-reply-mask','server-receive']
    errors=['none','timeout','connection-reset','connection-refused','ssl','certificate','os-error',
        'cancelled','incomplete-read','value-error','other']
    require(value['stages']=={str(i):v for i,v in enumerate(stages,1)})
    require(value['errorCodes']=={str(i):v for i,v in enumerate(errors)})
    require(type(value['rows']) is list and len(value['rows'])<=2048)
    previous=0
    for r in value['rows']:
        require(type(r) is list and len(r)==11 and all(type(v) is int for v in r))
        require(previous<=r[0]<=min(value['durationLimitNs'],through-value['originNs']))
        require(all(0<=r[i]<2**63 for i in (1,2,5)) and 1<=r[3]<=24 and 0<=r[4]<=3)
        require(0<=r[6]<=10 and 0<=r[8]<=10 and 0<=r[7]<=4095 and 0<=r[9]<=4095 and -1<=r[10]<=255)
        previous=r[0]
    return value

def negotiation_summary(probe, camera_rows, camera_origin):
    """Same-process order only. EOF/all-formats is never peer-negotiation proof."""
    require(type(camera_origin) is int and camera_origin > 0)
    rows=probe['rows'];origin=probe['originNs']
    spans={r[1]:(r[2],r[3]) for r in rows if r[4]==0}
    attempts=[r for r in rows if r[3]==1 and r[4]==0]
    def belongs(span,ancestor):
        seen=set()
        while span in spans and span not in seen:
            if span==ancestor:return True
            seen.add(span);span=spans[span][0]
        return False
    result=[]
    for i,begin in enumerate(attempts):
        children=[r for r in rows if belongs(r[1],begin[1])]
        finish=next((r for r in children if r[1]==begin[1] and r[4] in (1,2)),None)
        masks=[r[10] for r in children if r[3]==5 and r[4]==1]
        capabilities=[r[10] for r in children if r[3]==12 and r[4]==1]
        version=finish[10] if finish is not None and finish[4]==1 else None
        end=origin+finish[0] if finish is not None else None
        until=origin+attempts[i+1][0] if i+1<len(attempts) else 2**64
        acks=sum(r[1]==26 and end is not None and end<=r[0]+camera_origin<until for r in camera_rows)
        nonempty=bool(masks) and all(1<=n<=15 for n in masks)
        offered=nonempty and version==4 and bool(capabilities) and all(n==1 for n in capabilities)
        result.append({'attempt':i+1,'startedNs':origin+begin[0],'endedNs':end,
            'durationMs':finish[5]/1e6 if finish is not None else None,
            'returnedVersion':version,'nonemptyPeerMasks':nonempty,'maskValues':masks,
            'cameraCapabilityRead':bool(capabilities) and all(n==1 for n in capabilities),
            'frameAcksAfterThisOfferBeforeNext':acks,
            'negotiationEvidence':'v4-offer-and-later-frame-ack' if offered and acks else 'legacy-candidate-or-unknown',
            'errors':[{'stage':r[3],'code':r[6],'errno':r[7],'causeCode':r[8],'causeErrno':r[9]} for r in children if r[4]==2]})
    return {'attempts':result,'emptyMaskIsNotPeerAgreement':True,'frameAckIsSeparateEvidence':True,
        'clock':'one-process monotonic; no cross-host one-way latency claim',
        'serverReceiveEnteredNs':[origin+r[0] for r in rows if r[3]==24 and r[4]==0],
        'stages':[{'stage':r[3],'endedNs':origin+r[0],'durationMs':r[5]/1e6,'errorCode':r[6]} for r in rows if r[3] in (5,17,18,19,20) and r[4] in (1,2)]}
