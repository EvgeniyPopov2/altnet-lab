"""Единый запас по уровню по всему корпусу; никаких решений по DSP/PASS."""
import math
import numpy as np

RATE=48000
CEILING=30000.


def require(value,message):
    if not value:raise ValueError(message)


def clean_source(words,voice_scale,offset):
    cycles=[]
    for word in words:
        cycle=np.zeros(4*RATE)
        require(len(word)<=int(2.5*RATE),'Reference word does not fit its cycle')
        cycle[int(1.5*RATE):int(1.5*RATE)+len(word)]=np.asarray(word,dtype=float)*voice_scale
        cycles.append(cycle)
    return np.roll(np.tile(np.concatenate(cycles),3),offset)


def repeated_noise(noise,offset):
    require(len(noise)==4*RATE,'Expected four seconds of fixed keyboard source')
    return np.roll(np.tile(noise,9),offset)


def corpus(speakers,noises,variants):
    for speaker,words in speakers.items():
        for offset,voice_scale in variants:
            clean=clean_source(words,voice_scale,offset)
            for keyboard,noise in enumerate(noises):
                yield {'speaker':speaker,'keyboard':keyboard,'offsetSamples':offset,'voiceScale':voice_scale},clean,repeated_noise(noise,offset)


def plan(speakers,noises,variants):
    require(speakers and len(noises)>0 and variants,'Empty source corpus')
    maximum=0.;rows=[]
    for identity,clean,noise in corpus(speakers,noises,variants):
        mixed=clean+noise
        require(np.isfinite(clean).all() and np.isfinite(noise).all(),'Nonfinite source samples')
        peak=max(float(np.max(np.abs(clean))),float(np.max(np.abs(mixed))))
        maximum=max(maximum,peak)
        rows.append({**identity,'unscaledPeak':peak,
            'unscaledClippedSamples':int(np.count_nonzero((mixed>=32767)|(mixed<=-32768)))})
    require(math.isfinite(maximum) and maximum>0,'Invalid whole-corpus peak')
    scale=min(1.,CEILING/maximum)
    # Второй проход проверяет ВСЕ фактические смеси до запуска кодека.
    for row,(identity,clean,noise) in zip(rows,corpus(speakers,noises,variants)):
        require(all(row[k]==v for k,v in identity.items()),'Source corpus changed during preflight')
        scaled_clean=clean*scale;scaled_noise=noise*scale;mixed=scaled_clean+scaled_noise
        clipped=int(np.count_nonzero((mixed>=32767)|(mixed<=-32768)))
        clean_clipped=int(np.count_nonzero((scaled_clean>=32767)|(scaled_clean<=-32768)))
        peak=max(float(np.max(np.abs(scaled_clean))),float(np.max(np.abs(mixed))))
        require(clipped==clean_clipped==0 and peak<=CEILING+1e-6,'Headroom source preflight failed')
        a=float(np.dot(clean,clean));b=float(np.dot(noise,noise))
        require(a>0 and b>0,'No speech or noise in source condition')
        before=10*math.log10(a/b)
        after=10*math.log10(float(np.dot(scaled_clean,scaled_clean))/float(np.dot(scaled_noise,scaled_noise)))
        require(abs(after-before)<1e-9,'Global headroom changed speech-to-noise ratio')
        error=float(np.max(np.abs(mixed-mixed.astype('<i2').astype(float))))
        require(error<1.,'Unexpected PCM quantization')
        row.update(peakAfterCommonScale=peak,clippedSamples=clipped,cleanClippedSamples=clean_clipped,
                   floatSnrBeforeDb=before,floatSnrAfterDb=after,quantizationMaxAbsLSB=error)
    return {'version':'whole-corpus-headroom-v1','valid':True,'preflightBeforeNativeDSP':True,
        'ceilingPCM16':CEILING,'wholeCorpusUnscaledPeak':maximum,'commonScale':scale,
        'commonAttenuationDb':20*math.log10(scale),'sameScaleForSpeechAndNoise':True,
        'scaleSelectedUsing':'all source peaks only; no codec/filter/acceptance results',
        'floatSnrPreserved':True,'quantizationNote':'PCM16 truncation remains <1LSB; no claim of bit-exact SNR after quantization.',
        'conditions':rows}
