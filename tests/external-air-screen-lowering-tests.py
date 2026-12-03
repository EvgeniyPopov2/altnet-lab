"""Проверки lowering QA без X-сервера, native capture, ВМ или сети."""
import ctypes as C
from pathlib import Path
import runpy
import subprocess
import types
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
native = runpy.run_path(str(HERE/'external-air-screen-native.py'))
preflight = runpy.run_path(str(HERE/'external-air-screen-preflight.py'))
ns = native['tap'].__globals__
ps = preflight['lowering_preflight'].__globals__


class LoweringTests(unittest.TestCase):
    def test_tap_lowers_owned_window_then_uses_original_trusted_click(self):
        calls=[]
        def tap(browser, kind, label):calls.append(('trusted',browser,kind,label))
        namespace={'tap':tap}
        exec('def handle(self): pass', namespace)
        panel=types.SimpleNamespace(_screen_fixture={},b=object())
        panel.handle=types.MethodType(namespace['handle'],panel)
        with patch.dict(ns,lower_owned_window=lambda p:calls.append(('lower',p)),
            command=Mock(side_effect=AssertionError('xdotool must not lower'))):
            native['tap'](panel,'Показать экран')
        self.assertEqual(calls,[('lower',panel),('trusted',panel.b,'button','Показать экран')])

    def test_guard_failure_precedes_xlib_or_click(self):
        lib=Mock()
        for failure in ('scope','owner'):
            with self.subTest(failure=failure),patch.dict(ns,
                private_scope=Mock(side_effect=RuntimeError('scope') if failure=='scope' else None),
                own_window=Mock(side_effect=RuntimeError('owner') if failure=='owner' else None),lower_xlib=lib):
                with self.assertRaises(RuntimeError):native['lower_owned_window'](object())
        lib.assert_not_called()

    def fake_lower(self, move=True):
        state={'lowered':False}
        lib=types.SimpleNamespace(XOpenDisplay=Mock(return_value=123),XRaiseWindow=Mock(),XSync=Mock(),
            XCloseDisplay=Mock(),XLowerWindow=Mock(side_effect=lambda *a:state.update(lowered=move)))
        def tree(_,conn,window):
            self.assertEqual(conn,123)
            if window==42:return 1,100,[]
            if window==100:return 1,1,[42]
            self.assertEqual(window,1)
            return 1,0,[100,20] if state['lowered'] else [20,100]
        def wait(predicate,*args):
            if not predicate():raise RuntimeError('No stacking change')
        with patch.dict(ns,private_scope=Mock(),own_window=Mock(return_value={'window':42,'rootWindow':1}),
            lower_xlib=lambda:lib,x11_tree=tree,wait_for=wait),patch.dict(ns['os'].environ,DISPLAY=':99'),patch.object(ns['time'],'sleep'):
            result=native['lower_owned_window'](object(),prove=True)
        return result,lib

    def test_reparented_owned_window_moves_in_root_stack_and_connection_closes(self):
        result,lib=self.fake_lower()
        self.assertTrue(result['stackOrderChanged'])
        lib.XLowerWindow.assert_called_once_with(123,42)
        lib.XRaiseWindow.assert_called_once_with(123,42)
        lib.XCloseDisplay.assert_called_once_with(123)
        self.assertFalse(any(isinstance(v,int) and not isinstance(v,bool) for v in result.values()))

    def test_missing_stacking_change_fails(self):
        with self.assertRaisesRegex(RuntimeError,'No stacking change'):self.fake_lower(False)

    def test_query_tree_uses_unsigned_long_children_and_frees_allocation(self):
        children=(C.c_ulong*2)(0x100000001,0x100000002)
        def query(conn,window,root,parent,out,size):
            C.cast(root,C.POINTER(C.c_ulong))[0]=1
            C.cast(parent,C.POINTER(C.c_ulong))[0]=0
            C.cast(size,C.POINTER(C.c_uint))[0]=2
            C.cast(out,C.POINTER(C.POINTER(C.c_ulong)))[0]=C.cast(children,C.POINTER(C.c_ulong))
            return 1
        lib=types.SimpleNamespace(XQueryTree=query,XFree=Mock())
        self.assertEqual(native['x11_tree'](lib,123,1),(1,0,list(children)))
        lib.XFree.assert_called_once()

    def test_old_unsupported_command_and_real_lowering_proof_are_both_required(self):
        helpers={'private_scope':Mock(),'own_window':Mock(return_value={'window':42}),
            'lower_owned_window':Mock(return_value={'ownedWindowVerified':True,'lowerRequested':True,
                'stackOrderChanged':True,'privateDisplayVerified':True})}
        for code,message,expected in [(1,b'xdotool: Unknown command: windowlower\n',True),
                                      (0,b'',False),(1,b'No display',False)]:
            with self.subTest(code=code,message=message),patch.object(ps['subprocess'],'run',
                return_value=types.SimpleNamespace(returncode=code,stdout=b'',stderr=message)) as command:
                if expected:
                    result=preflight['lowering_preflight'](object(),helpers)
                    self.assertTrue(result['legacyCommandUnsupported'])
                    self.assertTrue(result['stackOrderChanged'])
                    self.assertEqual(command.call_args.args[0],['xdotool','windowlower','42'])
                else:
                    with self.assertRaises(RuntimeError):preflight['lowering_preflight'](object(),helpers)


if __name__=='__main__':unittest.main()
