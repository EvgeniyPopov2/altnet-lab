"""Pure globaljoin controls; synthetic metadata only, no DSP, model, waveform or network."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('joiner',HERE/'air-noise-wet-ceiling-join.py')
J=importlib.util.module_from_spec(spec);spec.loader.exec_module(J)
SOURCE='a'*40


def speech():
    return {'train':{'phrases':9,'threePartMatches':9,'interiorPhrases':9,'completeInterior':9,
        'phraseSequence':[0,1,2]*3,'sequenceBreaks':0,'incomplete':[]},'clippedSamples':0,
        'maxTimingErrorSeconds':0.,'maxAddedPhraseSpacingSeconds':0.,
        'scheduledParts':[{'occurrence':i,'word':i%3,'spreadSeconds':0.,'parts':[{'score':1.}]*3} for i in range(9)],
        'fixedGains':[{'occurrence':i,'word':i%3,'region':r,'gainDb':0.,'diagnosticRmsGainDb':0.}
            for i in range(9) for r in ('whole','part1','part2','part3')]}


def refresh(shard,ctx):
    for v,result in shard['results'].items():
        digest=hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()
        shard['rawSha256'][v]=digest;shard['run']['runs'][v]['resultSha256']=digest
    shard['comparison']=ctx['runner']['compare'](shard['results'],shard['run']['runs'])


def fixtures(ctx):
    shards=[]
    conditions={tuple(r[k] for k in ('speaker','keyboard','offsetSamples','voiceScale')) for r in ctx['reference']['cases']}
    headroom={'version':'whole-corpus-headroom-v1','valid':True,'preflightBeforeNativeDSP':True,
        'sameScaleForSpeechAndNoise':True,'commonScale':ctx['reference']['commonScale'],
        'ceilingPCM16':30000.,'floatSnrPreserved':True,'conditions':[
            {**dict(zip(('speaker','keyboard','offsetSamples','voiceScale'),identity)),
             'clippedSamples':0,'cleanClippedSamples':0,'peakAfterCommonScale':29000.,
             'quantizationMaxAbsLSB':.99,'floatSnrBeforeDb':12.,'floatSnrAfterDb':12.} for identity in sorted(conditions)]}
    for s in range(7):
        ids=list(range(s*8,s*8+8));results={}
        for v in J.VARIANTS:
            gain=1. if v=='rnnoise' else 2.;cases=[];renders=[]
            for i in ids:
                ref=ctx['reference']['cases'][i]
                measure=speech();noise=[{'occurrence':n,'rawReductionDb':8.,'gainCompensatedReductionDb':8.} for n in range(9)]
                verdict=ctx['accept'](measure,measure,measure,measure,noise)
                cases.append({'case':i,'voiceScale':ref['voiceScale'],'mode':ref['mode'],
                    'source':copy.deepcopy(measure),'cleanOpus':copy.deepcopy(measure),
                    'cleanFilter':copy.deepcopy(measure),'filtered':copy.deepcopy(measure),'noise':noise,
                    'delays':{k:{'valid':True} for k in ('off','filtered','preOpusDiagnostic')},**verdict})
                for branch in J.BRANCHES:
                    native=v!='rnnoise' and branch in ('clean-filter','filtered')
                    pcm=dict(domain='quantized-pcm16',samples=1735680,source36sSamples=1728000,
                        peakPcm16=1000.,source36sPeakPcm16=1000.,clippedSamples=0,source36sClippedSamples=0)
                    numeric=dict(nativeFloatAvailable=native,appliedMakeupGain=gain if native else 1.,
                        preConversionSaturationSamples=0,preOpus=pcm.copy(),postOpus=pcm.copy())
                    if native:numeric.update(domain='native-model-float32-before-pcm16',makeupGain=gain,
                        rawOutputSamples=1735200,rawModelOutputSha256='b'*64,rawFloatPeak=.1,afterGainFloatPeak=.1*gain,
                        source36sRawFloatPeak=.1,source36sAfterGainFloatPeak=.1*gain)
                    renders.append({'case':i,'branch':branch,'inputSha256':ref['cleanInputSha256' if branch in ('clean-opus','clean-filter') else 'noisyInputSha256'],
                        'preOpusSha256':'c'*64,'outputSha256':'d'*64,'samples':1735680,'sourceSamples':1728000,
                        'fixedTrailerSamples':7680,'numericLevels':numeric})
            parity=32 if v=='rnnoise' else 16
            r={'status':'measured','diagnosticValid':True,'accepted':False,'variant':v,'networkIsolated':True,
                'criterionChange':False,'numpyVersion':'1.26.4','full56AcceptanceExecuted':False,'caseIds':ids,
                'qaSourceCommit':SOURCE,'shardIndex':s,'referenceSha256':ctx['referenceSha256'],
                'driverSha256':ctx['helperSha256']['air-noise-wet-ceiling.py'],'criteriaSha256':ctx['helperSha256']['air-noise-reference.py'],
                'headroomPlannerSha256':ctx['helperSha256']['air-noise-headroom.py'],'fixtures':ctx['fixtures'],
                'headroom':copy.deepcopy(headroom),
                'fixedMakeupGain':gain,'makeupUsesFutureSamples':False,'makeupDryBlend':False,'makeupAutomaticGain':False,
                'makeupLevelValid':True,'allEightQualityPassed':True,'cases':cases,
                'modelSha256':None if v=='rnnoise' else ctx['manifest']['model']['sha256'],
                'codecGainPositionControl':{'realNativeOpus':True,'exactPreAndPost':True,'sourceSeconds':1,'recordsPerPass':58,'nativePasses':2,'gain':gain,'modelInference':False},
                'nativeProof':{'renders':renders,'originalParityRenders':parity,'originalParityRecordsPreAndPost':parity*1808*2,
                    'hops':0 if v=='rnnoise' else 57856,'startupZeroSamples':0 if v=='rnnoise' else 7680},
                'modelProof':{'modelSha256':ctx['manifest']['model']['sha256'],'bytes':ctx['manifest']['model']['bytes'],
                    'externalData':False,'customOperators':False,'intraThreads':1,'interThreads':1,'runtime':'1.20.1',
                    'provider':'CPUExecutionProvider','hop':480,'fft':960,'sampleRate':48000,'stateFloats':56436}}
            identities=J.pcm_expected(ids,v)
            if v=='rnnoise':identities|={(i,b) for i in ids if i%2==0 for b in ('clean-source','clean-opus','noisy-off')}
            r['pcmEvidence']=[{'case':i,'branch':b,'name':f'case-{i:03d}-{b}-first12s.wav','bytes':1152044,
                'sha256':'e'*64,'startSeconds':0,'seconds':12,'playbackGain':1.} for i,b in sorted(identities)]
            r.update(wetCeilingEnabled=v=='dpdfnet-ceiling',fixedExtraDelaySamples=480 if v=='dpdfnet-ceiling' else 0,
                ceilingSourceSha256=ctx['runner']['CEILING_SHA'],ceilingCodecControl={'realNativeOpus':True,'exactPreAndPost':True,
                'sourceSeconds':1,'records':58,'fixedExtraDelaySamples':480,'sourceDelaySamples':2400,'modelInference':False})
            if v=='dpdfnet-ceiling':
                for row in renders:
                    if row['branch'] not in ('clean-filter','filtered'):continue
                    row['numericLevels']['wetCeiling']={'hops':3616,'samples':1735680,'referenceDelaySamples':2400,
                        'algorithmicExtraDelaySamples':480,'usesFutureSamples':False,'dryBlend':False,'minimumGain':.5,
                        'energyWindowMs':100,'attackMs':20,'gainMinimum':.5,'gainMaximum':1.,'gainMean':.8,
                        'inputPeak':.1,'alignedInputPeak':.1,'rawWetPeak':.2,'outputPeak':.15,'envelopeOvershootDbMaximum':1.}
            results[v]=r
        run={'schema':'altnet-wet-ceiling-run-v1','status':'complete-diagnostic-not-accepted','diagnosticValid':True,
            'accepted':False,'artifactWithinBudget':True,'shardIndex':s,'caseIds':ids,'qaSourceCommit':SOURCE,
            'manifestSha256':ctx['manifestSha256'],'referenceSha256':ctx['referenceSha256'],'helperSha256':ctx['helperSha256'],
            'baselineFiles':{k:{'sha256':r['sha256'],'bytes':100} for k,r in ctx['manifest']['baselineFiles'].items()},
            'runtimeInstall':{'exitCode':0,'terminationReason':None},'offlinePreflight':{'exitCode':0,'terminationReason':None},
            'runs':{v:{'exitCode':0,'terminationReason':None} for v in J.VARIANTS}}
        shard={'run':run,'results':results,'rawSha256':{}};refresh(shard,ctx);shards.append(shard)
    return shards


class GlobalJoin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.ctx=J.context();cls.good=fixtures(cls.ctx)
    def check_rejected(self,mutate,refresh_results=True):
        value=copy.deepcopy(self.good);mutate(value)
        if refresh_results:
            for shard in value:refresh(shard,self.ctx)
        with self.assertRaises((J.Rejected,KeyError,ValueError)):J.join(value,SOURCE,self.ctx)
    def test_exact56_once_each_all_three_variants_and_never_accepted(self):
        result=J.join(self.good,SOURCE,self.ctx)
        self.assertTrue(result['diagnosticComplete']);self.assertFalse(result['accepted'])
        for v in J.VARIANTS:
            self.assertEqual([r['case'] for r in result['cases'][v]],list(range(56)))
            self.assertTrue(result['all56QualityAndLevelsPassed'][v])
    def test_missing_duplicate_wrong_shard_and_case_rejected(self):
        for mutation in (lambda s:s.pop(),lambda s:s.__setitem__(6,copy.deepcopy(s[0])),
            lambda s:s[0]['run'].update(shardIndex=True),lambda s:s[0]['results']['dpdfnet-ceiling']['cases'][1].update(case=0),
            lambda s:s[6]['results']['rnnoise']['caseIds'].pop()):self.check_rejected(mutation)
    def test_source_reference_helper_native_model_and_input_mixes_rejected(self):
        for mutation in (lambda s:s[2]['run'].update(qaSourceCommit='f'*40),
            lambda s:s[1]['run'].update(referenceSha256='f'*64),
            lambda s:s[3]['run']['helperSha256'].update({'air-noise-reference.py':'f'*64}),
            lambda s:s[4]['results']['dpdfnet-ceiling'].update(criteriaSha256='f'*64),
            lambda s:s[5]['results']['dpdfnet-2'].update(modelSha256='f'*64),
            lambda s:s[6]['results']['rnnoise']['nativeProof']['renders'][0].update(inputSha256='f'*64),
            lambda s:s[2]['results']['dpdfnet-ceiling']['modelProof'].update(hop=960)):
            self.check_rejected(mutation)
    def test_missing_native_codec_clipping_evidence_rejected(self):
        for mutation in (lambda s:s[0]['results']['rnnoise']['nativeProof'].update(originalParityRecordsPreAndPost=1),
            lambda s:s[0]['results']['dpdfnet-ceiling']['nativeProof'].update(hops=57855),
            lambda s:s[0]['results']['dpdfnet-2'].pop('codecGainPositionControl'),
            lambda s:s[0]['results']['dpdfnet-ceiling']['nativeProof']['renders'][0]['numericLevels']['postOpus'].pop('clippedSamples'),
            lambda s:s[0]['results']['rnnoise']['pcmEvidence'].pop(),
            lambda s:s[0]['run']['runs']['rnnoise'].update(terminationReason='timeout')):
            self.check_rejected(mutation)
    def test_raw_result_hash_and_stored_comparison_must_match(self):
        self.check_rejected(lambda s:s[0]['rawSha256'].update(rnnoise='f'*64),False)
        self.check_rejected(lambda s:s[0]['comparison'].update(diagnosticValid=False),False)
    def test_forged_quality_pass_rejected_by_actual_criteria(self):
        self.check_rejected(lambda s:s[0]['results']['dpdfnet-ceiling']['cases'][0]['filtered']['train'].update(phrases=8))
    def test_complete_real_quality_failure_is_not_missing_experiment(self):
        value=copy.deepcopy(self.good);result=value[0]['results']['dpdfnet-ceiling'];row=result['cases'][0]
        row['filtered']['train']['phrases']=8
        row.update(self.ctx['accept'](row['source'],row['cleanOpus'],row['cleanFilter'],row['filtered'],row['noise']))
        result['allEightQualityPassed']=False;refresh(value[0],self.ctx)
        joined=J.join(value,SOURCE,self.ctx)
        self.assertTrue(joined['diagnosticComplete']);self.assertFalse(joined['all56QualityAndLevelsPassed']['dpdfnet-ceiling'])
        self.assertFalse(joined['accepted'])
    def test_clipping_is_measured_quality_failure_never_universal_pass(self):
        value=copy.deepcopy(self.good);r=value[0]['results']['dpdfnet-2']
        r['nativeProof']['renders'][2]['numericLevels']['preConversionSaturationSamples']=1
        r['makeupLevelValid']=r['allEightQualityPassed']=False;refresh(value[0],self.ctx)
        result=J.join(value,SOURCE,self.ctx)
        self.assertTrue(result['diagnosticComplete']);self.assertFalse(result['levelsSafe']['dpdfnet-2'])
        self.assertFalse(result['all56QualityAndLevelsPassed']['dpdfnet-2'])
    def test_missing_calibration_does_not_turn_into_valid_measurement(self):
        self.check_rejected(lambda s:s[0]['results']['dpdfnet-ceiling']['cases'][0]['delays'].pop('off'))
    def test_folder_names_bound_to_run_and_json_duplicate_keys_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            for i in range(7):(root/f'altnet-noise-dpdfnet-full56-1-shard-{i}').mkdir()
            with self.assertRaises(J.Rejected):J.read_shards(root,2)
            file=root/'duplicate.json';file.write_text('{"a":1,"a":2}',encoding='utf-8')
            with self.assertRaises(J.Rejected):J.read_json(file)
    def test_pcm_private_path_and_missing_record_rejected(self):
        self.check_rejected(lambda s:s[0]['results']['rnnoise']['pcmEvidence'][0].update(name='../private.wav'))
    def test_headroom_rounding_allowed_but_identity_scale_ceiling_strict(self):
        value=copy.deepcopy(self.good)
        for r in value[3]['results'].values():
            r['headroom']['conditions'][0].update(floatSnrBeforeDb=12.000000000000002,
                floatSnrAfterDb=12.000000000000002)
        refresh(value[3],self.ctx)
        self.assertTrue(J.join(value,SOURCE,self.ctx)['diagnosticComplete'])
        for mutation in (lambda s:s[0]['results']['rnnoise']['headroom'].update(ceilingPCM16=32000),
            lambda s:s[0]['results']['rnnoise']['headroom']['conditions'].pop(),
            lambda s:s[0]['results']['rnnoise']['headroom']['conditions'][0].update(floatSnrAfterDb=13)):
            self.check_rejected(mutation)
    def test_rms_amplification_reported_without_inventing_upper_gate(self):
        value=copy.deepcopy(self.good)
        value[0]['results']['dpdfnet-2']['cases'][0]['cleanFilter']['fixedGains'][0]['diagnosticRmsGainDb']=6.59
        refresh(value[0],self.ctx);result=J.join(value,SOURCE,self.ctx)
        clean=result['diagnosticRmsGainDb']['dpdfnet-2']['cleanFilter']
        self.assertEqual(clean['finiteSegments'],56*36);self.assertEqual(clean['maxDb'],6.59)
        self.assertEqual(clean['normalMaxDb'],6.59)
        self.assertTrue(result['all56QualityAndLevelsPassed']['dpdfnet-2'])
        self.assertFalse(result['upperAmplificationBoundInOriginalCriteria']);self.assertFalse(result['accepted'])


if __name__=='__main__':unittest.main()
