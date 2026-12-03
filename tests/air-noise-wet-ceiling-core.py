"""Causal attenuation-only ceiling for an existing fixed twofold wet gain.

This never adds dry audio and never boosts the existing wet output. It can
only undo up to the existing x2 makeup. Input energy is total signal energy,
not an estimate of isolated speech loudness in keyboard noise.
"""
from collections import deque
import math
import numpy as np

RATE = 48000
HOP = 480
REFERENCE_DELAY_SAMPLES = 2400  # Pinned upstream+arrival adapter measured 50ms.
ENERGY_HOPS = 10               # Current/past 100ms, no future samples.
ATTACK_SECONDS = .020
MIN_GAIN = .5                  # At most undo fixed makeup2, never mute a tail.
QUANTIZATION_POWER = (1/32768)**2


class WetGainCeiling:
    def __init__(self): self.reset()

    def reset(self):
        self.delay = np.zeros(REFERENCE_DELAY_SAMPLES,dtype=np.float32)
        self.input_energy = deque([0.]*ENERGY_HOPS,maxlen=ENERGY_HOPS)
        self.wet_energy = deque([0.]*ENERGY_HOPS,maxlen=ENERGY_HOPS)
        self.gain_db = 0.
        self.pending = np.zeros(HOP,dtype=np.float32)
        self.pending_floor_db = 0.
        self.pending_input_power = 0.
        self.output_energy = deque([0.]*ENERGY_HOPS,maxlen=ENERGY_HOPS)
        self.output_reference_energy = deque([0.]*ENERGY_HOPS,maxlen=ENERGY_HOPS)
        self.metrics = {'hops':0,'gainMinimum':1.,'gainMaximum':0.,'gainMeanSum':0.,
            'rawWetPeak':0.,'outputPeak':0.,'inputPeak':0.,'alignedInputPeak':0.,
            'envelopeOvershootDbMaximum':0.,'samples':0,'nearSilenceFrozenHops':0,
            'currentEnergyProtectedHops':0,'gainStepMaximum':0.,'outputWithoutReferenceHops':0}

    def process(self, current_input, wet):
        for value in (current_input,wet):
            if not isinstance(value,np.ndarray) or value.shape!=(HOP,) or value.dtype!=np.dtype('float32') or not np.isfinite(value).all():
                raise ValueError('Expected one finite float32 480-sample hop')
        aligned = self.delay[:HOP].copy()
        self.delay[:-HOP]=self.delay[HOP:]
        self.delay[-HOP:]=current_input
        a = float(np.mean(aligned.astype(np.float64)**2))
        b = float(np.mean(wet.astype(np.float64)**2))
        self.input_energy.append(a); self.wet_energy.append(b)
        dry_power=sum(self.input_energy)/ENERGY_HOPS
        wet_power=sum(self.wet_energy)/ENERGY_HOPS
        previous=self.gain_db
        if max(dry_power,wet_power)<=QUANTIZATION_POWER:
            target=previous  # Do not release into a new boost during digital silence.
            self.metrics['nearSilenceFrozenHops']+=1
        elif wet_power>0:
            ratio=math.sqrt(max(dry_power,0.)/wet_power)
            # History must not keep reducing a currently weak consonant merely
            # because the preceding vowel had a larger wet/input energy ratio.
            # The current hop is already available; no future peak is read.
            current_ratio=math.sqrt(a/b) if b>QUANTIZATION_POWER else 1.
            if current_ratio>ratio:self.metrics['currentEnergyProtectedHops']+=1
            ratio=max(ratio,current_ratio)
            target=20*math.log10(max(MIN_GAIN,min(1.,ratio)))
        else:
            target=0.
        # Hold exactly one already available wet hop. Its gain starts at the
        # previous output endpoint and rises, when needed, to the current hop's
        # energy floor. Thus the NEXT output hop already starts above its own
        # floor: no residual history attenuation and no boundary gain switch.
        # This is fixed 10ms causal buffering, not a future-record oracle.
        held=self.pending
        floor=self.pending_floor_db
        held_reference_power=self.pending_input_power
        fraction=-math.expm1(-(HOP/RATE)/ATTACK_SECONDS)
        endpoint=previous+fraction*(floor-previous)
        self.gain_db=max(endpoint,floor,target)
        if previous+1e-12<floor:
            raise ValueError('Gain continuity/floor invariant failed')
        self.pending=wet.copy();self.pending_floor_db=target;self.pending_input_power=a
        if previous==self.gain_db==0.:
            result=held
            gain=np.ones(HOP,dtype=np.float32)
        else:
            db=np.linspace(previous,self.gain_db,HOP+1,dtype=np.float64)[1:]
            gain=np.power(10.,db/20.).astype(np.float32)
            result=held*gain
        if not np.isfinite(result).all() or float(gain.min())<MIN_GAIN or float(gain.max())>1.:
            raise ValueError('Invalid ceiling output')
        m=self.metrics;m['hops']+=1;m['samples']+=HOP
        m['gainMinimum']=min(m['gainMinimum'],float(gain.min()))
        m['gainMaximum']=max(m['gainMaximum'],float(gain.max()))
        m['gainMeanSum']+=float(np.mean(gain.astype(np.float64)))
        m['gainStepMaximum']=max(m['gainStepMaximum'],float(np.max(np.abs(np.diff(np.r_[10**(previous/20),gain.astype(np.float64)])))))
        for key,value in (('inputPeak',current_input),('alignedInputPeak',aligned),('rawWetPeak',wet),('outputPeak',result)):
            m[key]=max(m[key],float(np.max(np.abs(value))))
        self.output_energy.append(float(np.mean(result.astype(np.float64)**2)))
        self.output_reference_energy.append(held_reference_power)
        emitted=sum(self.output_energy)/ENERGY_HOPS
        reference=sum(self.output_reference_energy)/ENERGY_HOPS
        if reference>QUANTIZATION_POWER and emitted>0:
            # Compare actual emitted output and equally delayed input over the
            # identical trailing window. This is not a hard instantaneous cap.
            overshoot=10*math.log10(emitted/reference)
            m['envelopeOvershootDbMaximum']=max(m['envelopeOvershootDbMaximum'],overshoot)
        elif emitted>QUANTIZATION_POWER:m['outputWithoutReferenceHops']+=1
        return result

    def summary(self):
        return {**self.metrics,'gainMean':self.metrics['gainMeanSum']/self.metrics['hops'] if self.metrics['hops'] else 1.,
            'referenceDelaySamples':REFERENCE_DELAY_SAMPLES,'energyWindowMs':100,
            'attackMs':20,'recoveryPolicy':'one-held-hop continuous ramp to next available energy floor','minimumGain':MIN_GAIN,
            'algorithmicExtraDelaySamples':HOP,'usesFutureSamples':False,'dryBlend':False,
            'scope':'Gain only attenuates existing wet makeup2; noisy input RMS is not isolated speech loudness.'}
