"""Чистый анализ числовых рядов. Никогда не вычитает часы разных узлов."""
from collections import defaultdict
import math


def index(rows, code, epoch):
    result = {}
    for row in rows:
        if row[1] == code and row[2] == epoch:
            key = (row[3], row[4])
            if key in result:
                raise ValueError('Ambiguous frame key')
            result[key] = row
    return result


def cross_endpoint_alignment(sender_rows, receiver_rows, minimum=3):
    """Только последовательность PTS/size; различающиеся epochs сопоставляются явно.

    Sender firstWrite=47 и receiverHeader=40 имеют ровно один ряд на wire frame.
    Число epoch и абсолютные/относительные часы не участвуют в выборе пары.
    """
    outgoing = sorted({r[2] for r in sender_rows if r[1] == 47})
    incoming = sorted({r[2] for r in receiver_rows if r[1] == 40})
    candidates = []
    for a in outgoing:
        sent = index(sender_rows, 47, a)
        for b in incoming:
            received = index(receiver_rows, 40, b)
            shared = sent.keys() & received.keys()
            sent_order = [k for k in sent if k in shared]
            recv_order = [k for k in received if k in shared]
            if len(shared) >= minimum and sent_order == recv_order:
                candidates.append((a, b, len(shared)))
    # Две одинаковые последовательности после restart нельзя угадать по часам.
    valid = (bool(outgoing) and bool(incoming) and len(candidates) == len(outgoing) == len(incoming)
             and len({a for a,_,_ in candidates}) == len(outgoing)
             and len({b for _,b,_ in candidates}) == len(incoming))
    return {'matched':valid, 'epochPairs':candidates if valid else [],
            'ambiguousOrIncomplete':not valid, 'crossHostTimeSubtracted':False,
            'accepted':False}


def local_spans(rows, start_code, end_code, epoch, *, by_pts=False):
    """Один процесс/его monotonic domain. Неполные пары не становятся нулём."""
    starts, ends = index(rows,start_code,epoch), index(rows,end_code,epoch)
    if by_pts:
        def rekey(values):
            result={}
            for key,row in values.items():
                if key[0] in result:raise ValueError('Ambiguous PTS within epoch')
                result[key[0]]=row
            return result
        starts,ends=rekey(starts),rekey(ends)
    samples=[]
    for key in starts.keys() & ends.keys():
        a,b=starts[key],ends[key]
        if b[0]<a[0]:raise ValueError('Inverted local event order')
        samples.append({'ptsMs':a[3], 'size':b[4], 'durationNs':b[0]-a[0]})
    samples.sort(key=lambda r:r['ptsMs'])
    return {'samples':samples, 'missingStarts':len(ends.keys()-starts.keys()),
            'missingEnds':len(starts.keys()-ends.keys()), 'sameProcessClockOnly':True}


def local_wait_pairs(rows, start_code, end_code, epoch):
    """Повторные waits одного publisher — последовательные интервалы, не frame ACK.

    creditEnd намеренно не перечитывает изменившуюся очередь: PTS=-1. Пара относится
    к кадру, наблюдаемому до wait, но не обещает, что именно этот кадр затем отправлен.
    Одновременные begin одного epoch отвергаются (group sender вне данного probe).
    """
    pending=None;result=[];orphan_ends=0
    for row in rows:
        if row[2]!=epoch:continue
        if row[1]==start_code:
            if pending is not None:raise ValueError('Overlapping waits in local stream')
            pending=row
        elif row[1]==end_code:
            if pending is None:
                orphan_ends+=1;continue
            if row[0]<pending[0] or row[3] not in (-1,pending[3]):
                raise ValueError('Invalid local wait pair')
            result.append({'observedPtsBeforeWait':pending[3], 'durationNs':row[0]-pending[0]})
            pending=None
    return {'samples':result,'missingEnds':int(pending is not None),'missingStarts':orphan_ends,
            'sameProcessClockOnly':True,'waitedFrameNecessarilySent':False}


def presented_gap_keys(video):
    """Адаптер существующего UI counter: только top10 gaps и metadata, не hash/pixels.

    IPC→present остаётся объединённой границей decode/UI. ChromeUtils.now и Python
    monotonic не считаем одним domain даже на одном узле без отдельной калибровки.
    """
    required = ('complete','restored','motionVerified')
    if any(video.get(k) is not True for k in required):
        raise ValueError('Incomplete presented counter')
    gaps=video.get('worstFrameGaps')
    if type(gaps) is not list or len(gaps)>10:raise ValueError('Invalid gaps')
    result=[]
    for gap in gaps:
        values=[gap.get(k) for k in ('gapMs','fromMs','toMs')]
        if any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=240000 for v in values):
            raise ValueError('Invalid presented time')
        pair=[]
        for name in ('previousFrame','nextFrame'):
            frame=gap.get(name)
            if frame is None:
                pair.append(None);continue
            if (type(frame) is not dict or type(frame.get('epoch')) is not int or not 1<=frame['epoch']<=32
                    or type(frame.get('timestampUs')) is not int or not 0<=frame['timestampUs']<=0xffffffff*1000
                    or frame['timestampUs']%1000):
                raise ValueError('Invalid presented frame')
            pair.append([frame['epoch'],frame['timestampUs']//1000])
        result.append({'gapMs':values[0],'fromMs':values[1],'toMs':values[2],
                       'previous':pair[0],'next':pair[1],'tail':gap.get('tail') is True})
    return {'worstOnly':True,'gaps':result,'separateDecodeCompletionMeasured':False,
            'browserAndNativeClockSubtracted':False,'accepted':False}
