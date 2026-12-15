"""Локальная проверка измерений стенда без запуска Tor и доступа к ВМ."""
import io
import json
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import patch


runner=runpy.run_path(str(Path(__file__).with_name('verify-windows-mailbox.py')))


def sample(seconds, windows, ubuntu):
    return dict(seconds=seconds,event=[dict(transport='obfs4' if ready else 'none')
                                       for ready in (windows,ubuntu)])


class DiagnosticsTests(unittest.TestCase):
    def test_device_presence_is_not_a_receipt_and_restarts_have_separate_clocks(self):
        state=dict(phase='listening',enabled=1,connected=1,confirmed=1,review=0,errors=0,
                   marks=[1,2],contact=True,vote=True,changes=0,count=2)
        updated=dict(state,changes=1,count=3)
        rows=[dict(seconds=2,event=[dict(state,vote=False),state]),
              dict(seconds=5,event=[state,dict(state,confirmed=0)]),
              dict(seconds=8.5,event=[state,state]),
              dict(seconds=9,event={'round':0}),
              dict(seconds=50,event=[state,updated]),
              dict(seconds=54,event=[dict(updated,confirmed=0),updated]),
              dict(seconds=58,event=[updated,dict(updated,review=1)]),
              dict(seconds=69,event={'error':'TimeoutError'})]
        self.assertEqual(runner['device_windows'](rows),[
            dict(round=0,bothVisible=3,afterVisible=3.5,receipts=True,roundPassed=True),
            dict(round=1,bothVisible=4,afterVisible=4,receipts=False,roundPassed=False)])

    def test_device_visibility_ignores_progress_and_does_not_certify_an_incomplete_run(self):
        self.assertEqual(runner['device_windows']([dict(seconds=1,event={'progress':30})]),[])
        state=dict(phase='listening',enabled=1,connected=1,confirmed=1,review=0,errors=0,
                   marks=[1,2],contact=True,vote=True,changes=0,count=2)
        for field in ('errors','review'):
            self.assertFalse(runner['device_confirmed']([state,dict(state,**{field:1})],0))
        bad=dict(state,marks=[1])
        self.assertEqual(runner['device_windows']([dict(seconds=12,event=[state,bad])]),
            [dict(round=0,bothVisible=None,afterVisible=None,receipts=False,roundPassed=False)])
        self.assertFalse(runner['device_windows']([dict(seconds=12,event=[state,state])])[0]['roundPassed'])

    def test_reopened_profiles_do_not_inherit_the_previous_ready_state(self):
        events=[sample(8,True,True),dict(seconds=12,event='both reopened'),
                sample(13,False,False),sample(16,True,False),sample(24,True,True),
                dict(seconds=25,event='both retained after restart')]
        row=runner['delivery_windows'](events)['restart']
        self.assertEqual(row,dict(seconds=13,confirmed=True,firstReady=12,losses=0,
                         ready=1,unknown=1,unavailable=11,windowsOnlyMissing=0,
                         ubuntuOnlyMissing=8,bothMissing=3))
        row=runner['delivery_windows'](events[:-2]+[sample(280,True,True)])['restart']
        self.assertEqual((row['seconds'],row['confirmed'],row['firstReady']),(220,False,None))

    def test_bootstrap_logs_only_anonymous_progress_while_connecting(self):
        base=dict(progress=70,established=False,confirmed=False,warning=False)
        bad=[dict(base,host='hidden'),dict(base,confirmed=True),dict(base,progress=True),
             dict(base,warning=1),dict(base,progress=101)]
        lines=[json.dumps(dict(status='state',state=dict(phase='bridge'),mailboxBootstrap=row))+'\n'
               for row in [base,base,None,base,*bad]]
        node=runner['Node2'](SimpleNamespace(stdout=io.StringIO(''.join(lines))))
        with patch.dict(node.receive.__globals__,log=lambda row:seen.append(row)):
            seen=[]
            for _ in range(4):node.receive('state')
            for _ in bad:
                with self.assertRaises(AssertionError):node.receive('state')
            self.assertEqual(seen,[dict(ubuntuMailboxBootstrap=base)]*2)

    def test_interruption_overlaps_and_unknown_before_first_sample(self):
        events=[dict(seconds=2,event='queue survived restart'),sample(3,False,False),
                sample(7,True,False),sample(10,True,True),sample(14,False,True),
                sample(16,False,False),sample(18,True,True),
                dict(seconds=20,event='Windows to Ubuntu saved'),
                dict(seconds=21,event={'ubuntuBridge':{'available':False}}),
                dict(seconds=24,event='Ubuntu to Windows saved')]
        result=runner['delivery_windows'](events)
        self.assertEqual(result['queue'],dict(seconds=18,confirmed=True,firstReady=8,losses=1,
                          ready=6,unknown=1,unavailable=11,windowsOnlyMissing=2,
                          ubuntuOnlyMissing=3,bothMissing=6))
        self.assertEqual(result['reply']['ready'],4)
        self.assertEqual(result['reply']['losses'],0)

    def test_timeout_excludes_cleanup_and_keeps_repeated_loss(self):
        events=[sample(0,False,False),dict(seconds=1,event='queue survived restart'),
                sample(15,True,True),sample(30,True,False),sample(40,True,True),
                sample(50,True,False),sample(350,True,True)]
        row=runner['delivery_windows'](events)['queue']
        self.assertFalse(row['confirmed'])
        self.assertEqual(row['losses'],2)
        self.assertEqual(row['seconds'],300)
        self.assertEqual(row['ready'],25)
        self.assertEqual(row['ubuntuOnlyMissing'],261)

    def test_deduplicates_manager_snapshot_and_rejects_unexpected_data(self):
        base=dict(available=True,connected=True,progress=100,probes=0,internet='https',
                  starts=1,control=0,process=0,circuit=0,hop=0,deferred=1)
        bad=[dict(base,host='hidden'),dict(base,hop='private'),dict(base,process=-1),
             dict(base,internet='unknown-host'),dict(available=False,address='private')]
        lines=[json.dumps(dict(status='state',bridge=row))+'\n' for row in [base,base,*bad]]
        node=runner['Node2'](SimpleNamespace(stdout=io.StringIO(''.join(lines))))
        with patch.dict(node.receive.__globals__,log=lambda row:seen.append(row)):
            seen=[]
            node.receive('state')
            node.receive('state')
            for _ in bad:
                with self.assertRaises(AssertionError):
                    node.receive('state')
            self.assertEqual(seen,[dict(ubuntuBridge=base)])


if __name__=='__main__':
    unittest.main()
