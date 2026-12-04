"""Обычный Session, офлайн-пакет, доверенные пути и точная область Strong."""
import ast,asyncio,base64,csv,hashlib,io,json,os,runpy,stat,tempfile,unittest,zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
APP=ROOT/'browser/tor-browser/linux'
B=runpy.run_path(str(ROOT/'tools/strong/build.py'))
I=runpy.run_path(str(ROOT/'tools/strong/install.py'))
I=I['install'].__globals__
build=SimpleNamespace(**B['A'],MODULES=B['MODULES'])
def load_template(name):
    path=APP/'air_strong_loader.py'
    scope={'__file__':str(path),'__name__':'_loader_test'}
    exec(compile(path.read_bytes(),str(path),'exec'),scope)
    return scope
def wheel(content=b'print(1)', filename='pkg/code.py', tamper=False, extra=None):
    rows = [[filename, 'sha256=' + base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b'=').decode(), str(len(content))], ['pkg-1.dist-info/RECORD', '', '']]
    csvraw = io.StringIO(newline='')
    csv.writer(csvraw, lineterminator='\n').writerows(rows)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as z:
        z.writestr(filename, content + (b'x' if tamper else b''))
        z.writestr('pkg-1.dist-info/RECORD', csvraw.getvalue())
        if extra:
            z.writestr(*extra)
    return stream.getvalue()


class OfflineTests(unittest.TestCase):
    def test_record_hash_inventory_and_path_negatives(self):
        self.assertEqual(build.wheel_members(wheel())['pkg/code.py'], b'print(1)')
        for raw in (wheel(tamper=True), wheel(filename='../outside.py'), wheel(extra=('extra.py', b'x'))):
            with self.assertRaises(ValueError):
                build.wheel_members(raw)

    def test_duplicate_and_symlink_are_rejected(self):
        with self.assertWarns(UserWarning):
            duplicate = wheel(extra=('pkg/code.py', b'other'))
        with self.assertRaises(ValueError):
            build.wheel_members(duplicate)
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, 'w') as z:
            item = zipfile.ZipInfo('link')
            item.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(item, '/tmp/elsewhere')
        with self.assertRaises(ValueError):
            build.wheel_members(raw.getvalue())

    def test_reproducible_archive_is_exclusive(self):
        with tempfile.TemporaryDirectory() as folder:
            one, two = Path(folder) / 'one.gz', Path(folder) / 'two.gz'
            build.deterministic_archive({'b/x': b'123', 'a': b'a'}, one)
            build.deterministic_archive({'a': b'a', 'b/x': b'123'}, two)
            self.assertEqual(one.read_bytes(), two.read_bytes())
            with self.assertRaises(FileExistsError):
                build.deterministic_archive({'a': b'changed'}, one)


    def test_source_pins_and_payload_manifest(self):
        self.assertEqual(hashlib.sha256((APP/'voice_transport.py').read_bytes()).hexdigest(),B['VOICE_SHA'])
        self.assertEqual(hashlib.sha256((APP/'air_strong_loader.py').read_bytes()).hexdigest(),B['LOADER_SHA'])
        raw=(ROOT/'optional/strong/manifest.json').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),B['MANIFEST_SHA'])
        manifest=json.loads(raw)
        for name in B['MODULES']:
            data=(ROOT/'optional/strong/src'/name).read_bytes()
            self.assertEqual(dict(bytes=len(data),sha256=hashlib.sha256(data).hexdigest()),manifest['files'][name])

    def test_actual_lobby_default_session_and_presets(self):
        tree=ast.parse((APP/'contact_air.py').read_bytes())
        lobby=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Lobby')
        init=next(n for n in lobby.body if isinstance(n,ast.FunctionDef) and n.name=='__init__')
        calls=[n for n in ast.walk(init) if isinstance(n,ast.Call) and ast.unparse(n.func)=='voice.Session']
        self.assertEqual(len(calls),1);self.assertEqual(calls[0].args,[]);self.assertEqual(calls[0].keywords,[])
        config=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and ast.unparse(n.func)=='self.session.noise.configure']
        self.assertEqual(len(config),2);self.assertIn("arg['preset']",[ast.unparse(n.args[0]) for n in config])

    def test_normal_linux_assembler_includes_only_core_loader(self):
        tree=ast.parse((ROOT/'scripts/assemble-ubuntu-browser.py').read_bytes())
        groups=[n for n in ast.walk(tree) if isinstance(n,ast.Tuple) and any(isinstance(v,ast.Constant) and v.value=='air_playout.py' for v in n.elts)]
        self.assertEqual(len(groups),1)
        names=[v.value for v in groups[0].elts]
        self.assertEqual(names.count('air_strong_loader.py'),1)
        self.assertNotIn('air_dpdf.py',names)
        self.assertNotIn('dpdfnet2_48khz_hr.onnx',names)

    def test_scope_inverse_and_mutations_still_fail(self):
        import copy
        strip=runpy.run_path(str(HERE/'air-strong-scope.py'))['strip_strong']
        actual=ast.parse((APP/'voice_transport.py').read_bytes())
        baseline=ast.parse((HERE/'fixtures/strong/voice-stock.py').read_bytes())
        self.assertEqual(ast.dump(strip(actual)),ast.dump(baseline))
        for owner,name in (('Room','transmit'),('Session','receive'),('Pulse','play')):
            changed=copy.deepcopy(actual)
            cls=next(n for n in changed.body if isinstance(n,ast.ClassDef) and n.name==owner)
            method=next(n for n in cls.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==name)
            method.body.insert(0,ast.parse('raise RuntimeError("mutation")').body[0])
            self.assertNotEqual(ast.dump(strip(changed)),ast.dump(baseline))
        changed=copy.deepcopy(actual)
        cls=next(n for n in changed.body if isinstance(n,ast.ClassDef) and n.name=='Session')
        method=next(n for n in cls.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='filter_microphone')
        method.body=ast.parse('return None').body
        with self.assertRaises(ValueError):strip(changed)
        # A matching Strong statement in an unrelated method must survive.
        changed=copy.deepcopy(actual)
        cls=next(n for n in changed.body if isinstance(n,ast.ClassDef) and n.name=='Session')
        receive=next(n for n in cls.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='receive')
        receive.body.insert(0,ast.parse('self.strong_scope = None').body[0])
        self.assertNotEqual(ast.dump(strip(changed)),ast.dump(baseline))
        changed=copy.deepcopy(actual)
        cls=next(n for n in changed.body if isinstance(n,ast.ClassDef) and n.name=='Session')
        init=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='__init__')
        init.body.append(ast.parse('self.strong_scope = None').body[0])
        with self.assertRaises(ValueError):strip(changed)

    def test_source_controlled_no_workstation_or_download_dependency(self):
        for path in [* (ROOT/'tools/strong').glob('*.py'),APP/'air_strong_loader.py',* (ROOT/'optional/strong/src').glob('*.py')]:
            ast.parse(path.read_bytes(),feature_version=(3,10))
            text=path.read_text(encoding='utf-8')
            for bad in ('H:/','H:\\','air-noise-strong-pilot/candidate','urlopen(', 'pip install','requests.get('):
                self.assertNotIn(bad,text,str(path))


class InstallTests(unittest.TestCase):
    def test_writable_tools_are_rejected(self):
        bad=SimpleNamespace(st_mode=stat.S_IFDIR|0o777,st_uid=0)
        with mock.patch.object(Path,'lstat',return_value=bad):
            with self.assertRaises(ValueError):I['trusted_tools']()

    def test_cli_checks_tools_before_adjacent_imports(self):
        tree=ast.parse((ROOT/'tools/strong/install.py').read_bytes())
        check=next(i for i,n in enumerate(tree.body) if isinstance(n,ast.If) and any(isinstance(c,ast.Call) and isinstance(c.func,ast.Name) and c.func.id=='trusted_tools' for c in ast.walk(n)))
        imports=[i for i,n in enumerate(tree.body) if isinstance(n,ast.Assign) and isinstance(n.value,ast.Call) and ast.unparse(n.value.func)=='runpy.run_path']
        self.assertEqual(len(imports),1);self.assertLess(check,imports[0])

    def test_untrusted_or_symlink_parent_fails_before_files(self):
        for mode,uid in ((stat.S_IFDIR|0o777,0),(stat.S_IFDIR|0o755,1000),(stat.S_IFLNK|0o755,0)):
            with mock.patch.object(Path,'lstat',return_value=SimpleNamespace(st_mode=mode,st_uid=uid)):
                with self.assertRaises(ValueError):I['trusted_directory'](Path('/opt/app'))

    def test_dry_run_never_writes_or_replaces_core(self):
        with mock.patch.dict(I,os=SimpleNamespace(name='posix',path=SimpleNamespace(lexists=lambda p:False)),trusted_directory=lambda p:p,trusted_core=mock.Mock(),payload=lambda p:({'manifest.json':b'x'},{'archiveSha256':'a'})),mock.patch.object(tempfile,'mkdtemp',side_effect=AssertionError('write')):
            result=I['install'](Path('package'),Path('/usr/lib/app'))
        self.assertTrue(result['dryRun']);self.assertFalse(result['installed']);self.assertFalse(result['coreFilesChanged'])

    def test_existing_addon_rejected_even_without_execute(self):
        with mock.patch.dict(I,os=SimpleNamespace(name='posix',path=SimpleNamespace(lexists=lambda p:True)),trusted_directory=lambda p:p,trusted_core=mock.Mock(),payload=mock.Mock(side_effect=AssertionError('opened archive'))):
            with self.assertRaises(FileExistsError):I['install'](Path('package'),Path('/usr/lib/app'))

    def test_missing_or_changed_core_stops_before_package(self):
        with mock.patch.dict(I,os=SimpleNamespace(name='posix'),trusted_directory=lambda p:p,trusted_core=mock.Mock(side_effect=ValueError('bad core')),payload=mock.Mock(side_effect=AssertionError('opened archive'))):
            with self.assertRaises(ValueError):I['install'](Path('package'),Path('/usr/lib/app'))

    def test_native_install_transaction_in_private_temporary_tree(self):
        # Actual filesystem writes with identity checks mocked only because the
        # test runner is unprivileged. No application or model code is executed.
        if os.name!='posix':self.skipTest('Linux renameat2 transaction')
        with tempfile.TemporaryDirectory() as folder:
            app=Path(folder);source={'manifest.json':b'{}','runtime/sub/code.py':b'pass\n'}
            def checked(path,digest,limit=1024*1024):
                if path.name in ('voice_transport.py','air_strong_loader.py'):return
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),digest)
                self.assertEqual(limit,len(path.read_bytes()))
            with mock.patch.dict(I,trusted_directory=lambda p:Path(p),trusted_core=checked,payload=lambda p:(source,{'archiveSha256':'a'})),mock.patch.object(os,'geteuid',return_value=0):
                report=I['install'](app,app,True)
            self.assertTrue(report['installed']);self.assertFalse(report['coreFilesChanged'])
            self.assertEqual({p.relative_to(app/'air-strong-test').as_posix():p.read_bytes() for p in (app/'air-strong-test').rglob('*') if p.is_file()},source)
            self.assertFalse(any(app.glob('.air-strong-new-*')))


class BoundedArchiveTests(unittest.TestCase):
    def setUp(self):
        self.v=runpy.run_path(str(ROOT/'tools/strong/verify.py'))['verified_payload'].__globals__

    def test_size_and_symlink_rejected_before_open(self):
        for info in (SimpleNamespace(st_mode=stat.S_IFREG|0o644,st_size=65*1024*1024),SimpleNamespace(st_mode=stat.S_IFLNK|0o777,st_size=1)):
            with mock.patch.object(Path,'lstat',return_value=info),mock.patch.object(os,'open',side_effect=AssertionError('opened unbounded/symlink')):
                with self.assertRaises(ValueError):self.v['bounded_file'](Path('untrusted'),64*1024*1024)

    def test_duplicate_receipt_and_traversal_rejected(self):
        with self.assertRaises(ValueError):self.v['load'](b'{"archive":"a","archive":"b"}')
        for name in ('../outside','/etc/passwd','x\\y','C:other'):
            raw=json.dumps(dict(schema='altnet-strong-addon-build-v1',archive=name)).encode()
            with mock.patch.dict(self.v,bounded_file=mock.Mock(return_value=raw)):
                with self.assertRaises(ValueError):self.v['verified_payload'](Path('folder'))
                self.assertEqual(self.v['bounded_file'].call_count,1)

    def test_same_opened_bytes_survive_receipt_path_replacement(self):
        # Tiny format fixture; it is not a trusted Strong package. The installer
        # independently requires the measured fixed manifest/inventory hashes.
        data={'licenses/inventory.json':json.dumps({'wheels':[{'licenseFiles':[]}]*9}).encode(),
              'licenses/Apache-2.0.txt':b'license','runtime/example.bin':b'code'}
        manifest=build.canonical(dict(files={n:dict(bytes=len(b),sha256=build.sha(b)) for n,b in data.items()},nativeReady=True,productAccepted=False))
        files={'air-strong-test/'+n:b for n,b in data.items()}
        files.update({'air-strong-test/manifest.json':manifest,'voice_transport.py':b'voice','air_strong_loader.py':b'loader'})
        with tempfile.TemporaryDirectory() as folder:
            folder=Path(folder);archive=folder/'addon.tar.gz';build.deterministic_archive(files,archive)
            receipt=dict(schema='altnet-strong-addon-build-v1',archive=archive.name,archiveBytes=archive.stat().st_size,archiveSha256=build.sha(archive.read_bytes()),
                manifestSha256=build.sha(manifest),voiceSha256=build.sha(b'voice'),loaderSha256=build.sha(b'loader'),fileCount=len(files),expandedBytes=sum(map(len,files.values())),allWheelRecordsVerified=True,
                payloadInventorySha256=build.sha(build.canonical({n:dict(bytes=len(b),sha256=build.sha(b)) for n,b in sorted(files.items())})))
            path=folder/'build-receipt.json';path.write_bytes(build.canonical(receipt))
            original=os.open;opened=[]
            def open_once(target,flags,*args,**kwargs):
                opened.append(Path(target).name)
                if Path(target).name=='addon.tar.gz':
                    path.write_bytes(b'{"archive":"../../outside"}')
                return original(target,flags,*args,**kwargs)
            with mock.patch.object(os,'open',side_effect=open_once),mock.patch.object(Path,'read_bytes',side_effect=AssertionError('unbounded read')):
                result,read_receipt,actual=self.v['verified_payload'](folder)
            self.assertTrue(result['verified']);self.assertEqual(read_receipt,receipt);self.assertEqual(actual,files)
            self.assertEqual(opened,['build-receipt.json','addon.tar.gz'])
class LoaderTests(unittest.TestCase):
    def setUp(self):
        self.ns = load_template('loader.py')

    def test_missing_unsupported_and_failed_trust_never_exec(self):
        for support, error in ((False, None), (True, FileNotFoundError()), (True, ValueError('digest'))):
            with mock.patch.dict(self.ns, supported=lambda: support, trusted_read=mock.Mock(side_effect=error or AssertionError()), namespace=mock.Mock(side_effect=AssertionError())):
                self.assertIsNone(self.ns['factory']())
                self.ns['namespace'].assert_not_called()

    def test_pending_manifest_disables_without_optional_code(self):
        raw = build.canonical({'schema': 'altnet-strong-test-addon-v1', 'nativeReady': False})
        with mock.patch.dict(self.ns, MANIFEST_SHA=build.sha(raw), trusted_read=lambda p, n: raw):
            with self.assertRaisesRegex(ValueError, 'native-proof-pending'):
                self.ns['verify_payload']()

    def test_manifest_digest_cannot_enable_with_edited_boolean(self):
        raw = build.canonical({'schema': 'altnet-strong-test-addon-v1', 'nativeReady': True})
        with mock.patch.dict(self.ns, MANIFEST_SHA='0' * 64, trusted_read=lambda p, n: raw):
            with self.assertRaisesRegex(ValueError, 'manifest'):
                self.ns['verify_payload']()

    def test_parent_verifies_only_pure_modules_child_checks_everything(self):
        contents = {n: b'pass\n' for n in build.MODULES}
        contents['runtime/native.so'] = b'ELF'
        files = {n: {'bytes': len(b), 'sha256': build.sha(b)} for n, b in contents.items()}
        raw = build.canonical(dict(schema='altnet-strong-test-addon-v1', nativeReady=True, files=files))
        reads = []
        root = self.ns['ROOT']
        def read(path, limit):
            name = Path(path).relative_to(root).as_posix()
            reads.append(name)
            return raw if name == 'manifest.json' else contents[name]
        with mock.patch.dict(self.ns, MANIFEST_SHA=build.sha(raw), trusted_read=read):
            self.ns['verify_payload'](parent_only=True)
            self.assertEqual(reads, ['manifest.json', 'air_strong.py', 'air_noise_worker.py'])
            reads.clear()
            with mock.patch.object(os, 'walk', return_value=[(root, [], list(contents) + ['manifest.json'])]):
                self.ns['verify_payload']()
            self.assertIn('runtime/native.so', reads)
            contents['runtime/native.so'] = b'BAD'
            with mock.patch.object(os, 'walk', return_value=[(root, [], list(contents) + ['manifest.json'])]):
                with self.assertRaisesRegex(ValueError, 'digest'):
                    self.ns['verify_payload']()

    def test_extra_file_rejected_before_import(self):
        files = {str(i): {'bytes': 1, 'sha256': 'x'} for i in range(6)}
        raw = build.canonical(dict(schema='altnet-strong-test-addon-v1', nativeReady=True, files=files))
        with mock.patch.dict(self.ns, MANIFEST_SHA=build.sha(raw), trusted_read=lambda p, n: raw):
            with mock.patch.object(os, 'walk', return_value=[(self.ns['ROOT'], [], list(files) + ['manifest.json', 'evil.py'])]):
                with self.assertRaisesRegex(ValueError, 'inventory'):
                    self.ns['verify_payload']()

    def test_wrong_owner_writable_parent_symlink_before_open(self):
        gooddir = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=0)
        bads = [SimpleNamespace(st_mode=stat.S_IFDIR | 0o777, st_uid=0), SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=1000)]
        for bad in bads:
            with mock.patch.object(Path, 'lstat', return_value=bad), mock.patch.object(os, 'open') as op:
                with self.assertRaises(ValueError):
                    self.ns['trusted_read'](HERE / 'test_addon.py', 999999)
                op.assert_not_called()
        badfile = SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_uid=0)
        target = HERE / 'test_addon.py'
        with mock.patch.object(Path, 'lstat', lambda p: badfile if p == target else gooddir), mock.patch.object(os, 'open') as op:
            with self.assertRaises(ValueError):
                self.ns['trusted_read'](target, 999999)
            op.assert_not_called()

    def test_factory_fresh_instances_no_spawn_and_clean_child_environment(self):
        source = ROOT / 'optional/strong/src'
        verified = {name: (source / name).read_bytes() for name in ('air_strong.py', 'air_noise_worker.py')}
        class Filter:
            def reset(self): pass
            def configure(self, mode): self.mode = mode
        with mock.patch.dict(self.ns, supported=lambda: True, verify_payload=lambda **kw: verified, trusted_read=lambda p, n, **kw: b'loader'):
            make = self.ns['factory']()
            one, two = make(Filter), make(Filter)
        self.assertIsNot(one.worker, two.worker)
        self.assertIsNot(one, two)
        self.assertIsNone(one.worker.process_handle)
        self.assertEqual(one.worker.command[1:4], ('-I', '-S', '-B'))
        async def exercise():
            call = mock.AsyncMock(return_value='child')
            with mock.patch.object(asyncio, 'create_subprocess_exec', call):
                self.assertEqual(await one.worker.spawn('x'), 'child')
            env = call.call_args.kwargs['env']
            self.assertNotIn('PYTHONPATH', env)
            self.assertNotIn('LD_PRELOAD', env)
            self.assertEqual(call.call_args.kwargs['cwd'], '/')
        asyncio.run(exercise())

    def test_fresh_ordinary_modes_are_original_filter_without_worker_spawn(self):
        source = ROOT / 'optional/strong/src'
        verified = {name: (source / name).read_bytes() for name in ('air_strong.py', 'air_noise_worker.py')}
        class Filter:
            def reset(self): pass
            def configure(self, mode): self.mode = mode
            def process(self, pcm): return pcm if self.mode in ('off', 'music') else pcm[::-1]
        with mock.patch.dict(self.ns, supported=lambda: True, verify_payload=lambda **kw: verified, trusted_read=lambda p, n, **kw: b'loader'):
            make = self.ns['factory']()
        async def exercise():
            for mode in ('off', 'music', 'balanced'):
                pipeline = make(Filter)
                pipeline.worker.spawn = mock.AsyncMock(side_effect=AssertionError('unexpected spawn'))
                pipeline.configure(mode)
                expected = Filter(); expected.configure(mode)
                pcm = bytes(range(192)) * 10
                self.assertEqual(await pipeline.process(pcm), (expected.process(pcm), False))
                self.assertFalse(pipeline.armed)
                pipeline.worker.spawn.assert_not_called()
                await pipeline.close()
        asyncio.run(exercise())

    def test_python_architecture_and_os_mismatch(self):
        import sys
        with mock.patch.object(sys, 'platform', 'linux'), mock.patch.object(sys, 'version_info', (3, 10)), mock.patch.object(self.ns['platform'], 'machine', return_value='x86_64'):
            with mock.patch.dict(self.ns, trusted_read=lambda p, n: b'ID=ubuntu\nVERSION_ID="22.04"\n'):
                self.assertTrue(self.ns['supported']())
                with mock.patch.object(self.ns['platform'], 'machine', return_value='aarch64'):
                    self.assertFalse(self.ns['supported']())
                with mock.patch.object(sys, 'version_info', (3, 12)):
                    self.assertFalse(self.ns['supported']())
            with mock.patch.dict(self.ns, trusted_read=lambda p, n: b'ID=ubuntu\nVERSION_ID="24.04"\n'):
                self.assertFalse(self.ns['supported']())

    def test_child_revalidates_before_changing_path(self):
        import sys
        before = list(sys.path)
        with mock.patch.dict(self.ns, supported=lambda: True, verify_payload=mock.Mock(side_effect=ValueError('bad payload'))), mock.patch.object(sys, 'flags', SimpleNamespace(isolated=1, no_site=1)), mock.patch.object(sys, 'dont_write_bytecode', True):
            with self.assertRaisesRegex(ValueError, 'bad payload'):
                self.ns['child'](123)
        self.assertEqual(sys.path, before)

    def test_parent_death_guard_precedes_large_payload_and_model_import(self):
        import sys
        events = []
        def verify(**kwargs):
            if kwargs.get('parent_only'):
                events.append('small-verify')
                return {'air_noise_worker.py': b'pass'}
            events.append('large-verify')
            raise ValueError('controlled-stop')
        def namespace(name, raw):
            return {'parent_lifetime': lambda pid: events.append(('parent-guard', pid))}
        with mock.patch.dict(self.ns, supported=lambda: True, verify_payload=verify, namespace=namespace), mock.patch.object(sys, 'flags', SimpleNamespace(isolated=1, no_site=1)), mock.patch.object(sys, 'dont_write_bytecode', True):
            with self.assertRaisesRegex(ValueError, 'controlled-stop'):
                self.ns['child'](123)
        self.assertEqual(events, ['small-verify', ('parent-guard', 123), 'large-verify'])

    def test_actual_session_default_path_and_explicit_factory(self):
        modified = (APP / 'voice_transport.py').read_bytes()
        tree = ast.parse(modified)
        session = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Session')
        init = next(n for n in session.body if isinstance(n, ast.FunctionDef) and n.name == '__init__')
        # Actual initializer, with only external meter/filter dependencies mocked.
        selected = mock.Mock(return_value=SimpleNamespace(on_strong=None))
        optional = mock.Mock(return_value=selected)
        ns = dict(Meter=lambda: None, MicrophoneFilter=lambda: 'RN', _optional_strong_factory=optional)
        cls = ast.ClassDef(name='Session', bases=[], keywords=[], body=[init], decorator_list=[])
        exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), 'actual-session', 'exec'), ns)
        ns['Session'].ensure_strong_preload = lambda self: None
        a = ns['Session']()
        self.assertIs(a.strong_factory, selected)
        optional.assert_called_once()
        optional.reset_mock()
        ns['Session'](strong_factory=selected)
        optional.assert_not_called()
        optional.return_value = None
        self.assertEqual(ns['Session']().noise, 'RN')



if __name__=='__main__':unittest.main()
