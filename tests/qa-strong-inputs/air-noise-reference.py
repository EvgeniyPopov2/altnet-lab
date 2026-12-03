"""Числовые критерии v2: чистый контроль, фиксированные окна, без native DSP."""
import math
import numbers
import numpy as np

RATE = 16000
EXPECTED = 9
PART = RATE // 8
MAX_DELAY = .120


def finite(value):
    return isinstance(value, numbers.Real) and not isinstance(value, bool) and math.isfinite(float(value))


def require(value, message):
    if not value:raise ValueError(message)


def part_offsets(word):
    energy = np.r_[0., np.cumsum(np.asarray(word, dtype=float)**2)]
    require(len(word) >= PART and energy[-1] > 0, 'Reference has no measurable speech')
    return [max(0, min(int(np.searchsorted(energy, energy[-1]*fraction))-PART//2,
                       len(word)-PART)) for fraction in (.15, .50, .85)]


def calibrate_delay(clean_source, clean_output):
    """Одна задержка из отдельной чистой ветки; noisy output её не подбирает."""
    a, b = np.asarray(clean_source, dtype=float), np.asarray(clean_output, dtype=float)
    require(len(a) == len(b) and len(a) > RATE and np.dot(a,a)>0 and np.dot(b,b)>0,
            'Invalid delay calibration source')
    size = 1 << (2*len(a)-1).bit_length()
    dots = np.fft.irfft(np.conj(np.fft.rfft(a,size))*np.fft.rfft(b,size),size)
    # Нельзя компенсировать большую паузу поиском произвольного позднего слова.
    limit = round(MAX_DELAY*RATE)
    lag = int(np.argmax(dots[:limit+1]))
    x, y = a[:len(a)-lag] if lag else a, b[lag:]
    corr = float(np.dot(x,y)/max(1., math.sqrt(float(np.dot(x,x)*np.dot(y,y)))))
    require(lag < limit and finite(corr) and corr >= .55, 'Unvalidated clean calibration')
    return {'samples':lag, 'seconds':lag/RATE, 'correlation':corr,
            'source':'independent-clean-branch', 'perPartRealignment':False}


def fixed_gain_rows(recording, reference, words, starts, delay_samples, reference_delay_samples):
    rows=[]
    for occurrence, start in enumerate(starts):
        word = words[occurrence%3]
        regions=[('whole',0,len(word))]+[(f'part{index+1}',offset,PART)
                    for index,offset in enumerate(part_offsets(word))]
        for region,offset,length in regions:
            base=round(start*RATE)+offset
            a=np.asarray(reference[base+reference_delay_samples:base+reference_delay_samples+length],dtype=float)
            b=np.asarray(recording[base+delay_samples:base+delay_samples+length],dtype=float)
            gain=None;rms_gain=None;correlation=None
            if len(a)==len(b)==length and np.dot(a,a)>0:
                ratio=float(np.dot(a,b)/np.dot(a,a))
                if ratio>0 and finite(ratio):gain=20*math.log10(ratio)
                input_energy=float(np.dot(a,a));output_energy=float(np.dot(b,b))
                if output_energy>0:
                    rms_gain=10*math.log10(output_energy/input_energy)
                    correlation=float(np.dot(a,b)/math.sqrt(input_energy*output_energy))
            rows.append({'occurrence':occurrence, 'word':occurrence%3, 'region':region,
                         'gainDb':gain, 'projectionDb':gain, 'diagnosticRmsGainDb':rms_gain,
                         'diagnosticFixedCorrelation':correlation,
                         'gainDefinition':'coherent projection, not RMS loudness',
                         'sourceStartSample':base, 'samples':length})
    return rows


def measure(recording, words, starts, probe, delay, *, reference=None, reference_delay=0):
    require(len(words)==3 and len(starts)==EXPECTED, 'Expected exactly three repeated reference words')
    train=probe['speech_train'](recording,words,True)
    phrase_starts=train.get('phraseSeconds',[])
    expected=[s+delay/RATE for s in starts]
    timing=None
    added=None
    if len(phrase_starts)==EXPECTED:
        timing=max(abs(float(a)-b) for a,b in zip(phrase_starts,expected))
        added=max([0.]+[(phrase_starts[i+1]-phrase_starts[i])-(starts[i+1]-starts[i])
                        for i in range(EXPECTED-1)])
    parts=[]
    for occurrence,start in enumerate(expected):
        evidence=probe['word_evidence'](recording,words[occurrence%3],start,PART)
        spread=max(p['start'] for p in evidence)-min(p['start'] for p in evidence) if len(evidence)==3 else None
        parts.append({'occurrence':occurrence,'word':occurrence%3,'parts':evidence,'spreadSeconds':spread})
    gains=[] if reference is None else fixed_gain_rows(recording,reference,words,starts,delay,reference_delay)
    return {'train':train,'scheduledParts':parts,'fixedGains':gains,
            'maxTimingErrorSeconds':timing,'maxAddedPhraseSpacingSeconds':added,
            'clippedSamples':int(np.count_nonzero((recording>=32767)|(recording<=-32768)))}


def speech_failures(measurement, *, require_gains=False):
    failures=[]
    train=measurement.get('train',{})
    for key in ('phrases','threePartMatches','interiorPhrases','completeInterior'):
        if type(train.get(key)) is not int or train[key]!=EXPECTED:failures.append('speech:'+key)
    if (train.get('phraseSequence')!=[0,1,2]*3 or type(train.get('sequenceBreaks')) is not int
        or train['sequenceBreaks']!=0 or train.get('incomplete')!=[]):
        failures.append('speech:order-or-incomplete')
    for key in ('maxTimingErrorSeconds','maxAddedPhraseSpacingSeconds'):
        if not finite(measurement.get(key)) or not 0<=measurement[key]<=.12:failures.append('speech:'+key)
    parts=measurement.get('scheduledParts',[])
    if len(parts)!=EXPECTED:failures.append('speech:scheduled-parts-missing')
    for occurrence,row in enumerate(parts):
        evidence=row.get('parts',[])
        if (row.get('occurrence')!=occurrence or row.get('word')!=occurrence%3 or len(evidence)!=3 or
            any(not finite(part.get('score')) or part['score']<.55 for part in evidence) or
            not finite(row.get('spreadSeconds')) or not 0<=row['spreadSeconds']<=.12):
            failures.append('speech:part-'+str(occurrence))
    if type(measurement.get('clippedSamples')) is not int or measurement['clippedSamples']!=0:
        failures.append('speech:clipping')
    if require_gains:
        gains=measurement.get('fixedGains',[])
        expected=[(i,i%3,part) for i in range(EXPECTED) for part in ('whole','part1','part2','part3')]
        identities=[(r.get('occurrence'),r.get('word'),r.get('region')) for r in gains]
        if identities!=expected or any(not finite(row.get('gainDb')) or row['gainDb'] < -6 for row in gains):
            failures.append('speech:individual-fixed-gain-below-minus6dB')
    return failures


def noise_windows(noise_source, clean_source, starts):
    """Пять самых громких 20-мс окон выбирает только исходный шум, не выход."""
    result=[]
    for occurrence,start in enumerate(starts):
        first=round((start-.5)*RATE)
        windows=[]
        for offset in range(0,round(.4*RATE),320):
            index=first+offset
            segment=noise_source[index:index+320]
            require(len(segment)==320 and not np.any(clean_source[index:index+320]), 'Noise window includes speech')
            windows.append((float(np.mean(np.asarray(segment,dtype=float)**2)),index))
        selected=sorted(windows,reverse=True)[:5]
        require(len(selected)==5 and sum(power for power,_ in selected)>0,'Empty source noise window')
        result.append({'occurrence':occurrence,'sourceStarts':[index for _,index in selected], 'samples':320})
    return result


def noise_reduction(dry, filtered, windows, dry_delay, filtered_delay, minimum_voice_gain):
    rows=[]
    for row in windows:
        powers=[]
        for signal,delay in ((dry,dry_delay),(filtered,filtered_delay)):
            regions=[np.asarray(signal[index+delay:index+delay+320],dtype=float) for index in row['sourceStarts']]
            require(len(regions)==5 and all(len(r)==320 for r in regions),'Noise output window incomplete')
            powers.append(float(np.mean([np.mean(region**2) for region in regions])))
        raw=10*math.log10(max(powers[0],1e-12)/max(powers[1],1e-12)) if powers[0]>0 else None
        compensated=raw+min(0.,minimum_voice_gain) if finite(raw) and finite(minimum_voice_gain) else None
        rows.append({'occurrence':row['occurrence'],'dryPower':powers[0],'filteredPower':powers[1],
                     'rawReductionDb':raw,'gainCompensatedReductionDb':compensated})
    return rows


def accept(source, clean_opus, clean_filter, filtered, noise):
    invalid=['source:'+failure for failure in speech_failures(source)]
    invalid+=['clean-opus:'+failure for failure in speech_failures(clean_opus,require_gains=True)]
    failures=['clean-filter:'+failure for failure in speech_failures(clean_filter,require_gains=True)]
    failures+=['filtered:'+failure for failure in speech_failures(filtered,require_gains=True)]
    if len(noise)!=EXPECTED or [r.get('occurrence') for r in noise]!=list(range(EXPECTED)):
        failures.append('noise:windows-missing')
    for row in noise:
        if any(not finite(row.get(key)) or row[key]<6 for key in ('rawReductionDb','gainCompensatedReductionDb')):
            failures.append('noise:reduction-below6dB-'+str(row.get('occurrence')))
    return {'passed':not invalid and not failures,
            'classification':'source-control-invalid' if invalid else 'filter-failed' if failures else 'passed',
            'sourceControlFailures':invalid,'filterFailures':failures,
            'noisyOffRecognitionUsedAsPassGate':False}
