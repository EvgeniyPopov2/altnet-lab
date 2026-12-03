"""Pure preflight controls: no display, subprocess, capture or VM access."""
import asyncio
import hashlib
from pathlib import Path
import runpy
import stat
import struct
import types
import unittest
from unittest.mock import Mock, patch

qa=runpy.run_path(str(Path(__file__).with_name('external-air-screen-preflight.py')))
scope=qa['run'].__globals__


class PreflightTests(unittest.TestCase):
    def test_only_exact_owned_window_arguments_are_accepted(self):
        info={'window':42,'rootWindow':1}
        args=['-f','x11grab','-draw_mouse','1','-framerate','30','-window_id','42','-i',':91']
        settings=qa['settings_from_selection'](args,info,':91')
        self.assertEqual(settings[3]['window_id'],'42')
        for value in (args[:6]+args[8:],args[:-1]+[':92'],args[:7]+['1']+args[8:],args+['extra']):
            with self.subTest(value=value),self.assertRaises(RuntimeError):
                qa['settings_from_selection'](value,info,':91')
        with self.assertRaises(RuntimeError):qa['settings_from_selection'](args,{'window':42,'rootWindow':42},':91')

    def test_actual_picker_tasks_cancel_and_fresh_window_selection(self):
        async def exercise(cancel):
            event=asyncio.Event();stage={'value':'initial'};calls=[]
            async def screen_input(fps):
                self.assertEqual(fps,30)
                await event.wait();stage['value']='finished'
                if cancel:raise ValueError('cancelled')
                return ['-f','x11grab','-draw_mouse','1','-framerate','30','-window_id','42','-i',':91']
            def command(*args):
                calls.append(args)
                if args[-1]=='Escape' or args[-1]=='1':event.set()
                elif args[-1]=='Return':stage['value']='selector'
            def processes():
                if stage['value']=='selector':return [{'executable':'xwininfo','argv':[b'xwininfo',b'-int',b':91']}],True
                return [],True
            helpers={'own_window':lambda _:dict(window=42,rootWindow=1),
                     'processes':processes,'picker_window':lambda:'321','command':command}
            with patch.dict(scope['os'].environ,DISPLAY=':91'):
                result=await qa['select_source'](object(),helpers,{'screen_input':screen_input},cancel=cancel)
            return result,calls
        cancelled,calls=asyncio.run(exercise(True))
        self.assertEqual(cancelled,{'cancelled':True,'captureInactive':True})
        self.assertEqual(len(calls),1);self.assertEqual(calls[0][-1],'Escape')
        settings,calls=asyncio.run(exercise(False))
        self.assertEqual(settings[3]['window_id'],'42')
        self.assertEqual(calls[0][-2:],('Home','Return'))
        self.assertEqual(calls[1][-4:],('640','360','click','1'))

    def test_ambiguous_worker_inspection_is_never_an_inactive_proof(self):
        with self.assertRaises(RuntimeError):qa['no_workers']({'processes':lambda:([],False)})
        self.assertFalse(qa['no_workers']({'processes':lambda:([{'pid':1}],True)}))

    def test_actual_packet_parser_rejects_stale_incomplete_and_wrong_geometry(self):
        record=struct.Struct('!IIB');pixels=types.SimpleNamespace(tobytes=lambda:b'synthetic')
        frame=types.SimpleNamespace(width=1280,height=720,to_ndarray=lambda **k:pixels)
        decoder=lambda raw:[frame]
        self.assertEqual(qa['inspect_packet'](record.pack(3,10,0),b'abc',record,decoder,9)[0],10)
        for header,payload,previous in ((record.pack(3,10,0),b'ab',9),(record.pack(3,10,0),b'abc',10),
                (record.pack(0,10,0),b'',9),(b'x',b'abc',9)):
            with self.subTest(header=header),self.assertRaises(RuntimeError):
                qa['inspect_packet'](header,payload,record,decoder,previous)
        frame.width=640
        with self.assertRaises(RuntimeError):qa['inspect_packet'](record.pack(3,10,0),b'abc',record,decoder,9)

    def fake_run(self,*,exercise_error=False,cleanup_ok=True,source_ok=True):
        blob=b'pinned source';capture=Mock()
        capture.lstat.return_value=types.SimpleNamespace(st_mode=stat.S_IFREG|0o644)
        capture.is_symlink.return_value=False;capture.read_bytes.return_value=blob
        helpers={'private_scope':Mock(),'processes':lambda:([],True),'fixture_start':Mock(return_value={'ownedWindowReady':True}),
                 'fixture_stop':Mock(return_value={'passed':cleanup_ok,'processStopped':True})}
        async def exercise(*args):
            if exercise_error:raise RuntimeError('private text must not be reported')
            return {'cancelled':True,'selectedWindowVerified':True,'desktopCapture':False,
                    'decodedFrames':12,'captureCleanup':{'passed':True}}
        with patch.dict(scope,CAPTURE=capture,CAPTURE_SHA=hashlib.sha256(blob if source_ok else b'other').hexdigest(),
                        exercise=exercise,lowering_preflight=lambda *args:{'stackOrderChanged':True}),patch.object(scope['runpy'],'run_path',return_value={}):
            return qa['run'](types.SimpleNamespace(),helpers),helpers

    def test_component_scope_stays_explicit_even_when_successful(self):
        result,helpers=self.fake_run()
        self.assertTrue(result['passed']);self.assertTrue(result['componentOnly'])
        self.assertTrue(result['uiRoomConsentNotTested']);self.assertTrue(result['networkNegotiationNotTested'])
        helpers['fixture_stop'].assert_called_once()

    def test_error_always_cleans_fixture_without_private_text(self):
        result,helpers=self.fake_run(exercise_error=True)
        self.assertFalse(result['passed']);self.assertEqual(result['failureClass'],'RuntimeError')
        self.assertNotIn('private text',repr(result));helpers['fixture_stop'].assert_called_once()

    def test_cleanup_failure_cannot_pass(self):
        result,_=self.fake_run(cleanup_ok=False)
        self.assertFalse(result['passed'])

    def test_source_mismatch_fails_before_fixture_start(self):
        with self.assertRaises(RuntimeError):self.fake_run(source_ok=False)


if __name__=='__main__':unittest.main()
