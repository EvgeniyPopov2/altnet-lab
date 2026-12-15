"""Сверка локальных отчётов трёх ВМ, панели Linux и двух запусков Windows."""
from pathlib import Path
import argparse
import sys
from datetime import datetime, timedelta
import hashlib
import json
import runpy
import struct
import zipfile


def require(condition, label):
    if not condition:
        raise ValueError(label)


def fields(data, keys, value=True):
    for key in keys.split():
        require(data.get(key) is value, key)


def match_zip_time(path, expected):
    # Две ранние упаковки имели разные DOS timestamps на добавленных файлах.
    # Проверяем SHA-256 всего архива, варьируя только метку времени в памяти.
    # Ни один файл, эталонная сумма и исходный протокол не меняются.
    data = bytearray(path.read_bytes())
    if hashlib.sha256(data).hexdigest() == expected:
        return 'exact'
    prefix = 'moz-src/browser/components/abouttor/'
    modules = {prefix + name for name in ('WorkspaceRecords.sys.mjs','NativeWorkspaceShell.sys.mjs',
               'AccountRecordsFrame.js','WorkspaceRecordsFrame.js','VoiceSession.sys.mjs')}
    offsets = []
    with zipfile.ZipFile(path) as archive:
        position = archive.start_dir
        stamp = datetime(*archive.infolist()[-1].date_time)
        for info in archive.infolist():
            require(data[position:position+4] == b'PK\x01\x02', 'ZIP central directory')
            if info.filename in modules or info.filename.startswith('altnet-workspace-client/'):
                require(data[info.header_offset:info.header_offset+4] == b'PK\x03\x04', 'ZIP local header')
                offsets.extend((position+12,info.header_offset+10))
            position += 46 + sum(struct.unpack_from('<HHH',data,position+28))
    for delta in range(2,122,2):
        trial = stamp - timedelta(seconds=delta)
        for offset in offsets:
            struct.pack_into('<HH',data,offset,(trial.hour<<11)|(trial.minute<<5)|(trial.second//2),
                             ((trial.year-1980)<<9)|(trial.month<<5)|trial.day)
        if hashlib.sha256(data).hexdigest() == expected:
            return 'same files, ZIP timestamp '+trial.isoformat()
    raise ValueError('Linux panel differs beyond ZIP timestamps')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('linux', type=Path)
    parser.add_argument('windows', type=Path)
    parser.add_argument('secret', type=Path)
    parser.add_argument('--edits', type=Path, required=True)
    parser.add_argument('network', nargs=3, type=Path)
    args = parser.parse_args()
    runner = runpy.run_path(str(Path(__file__).with_name('verify-gecko-tor-signed-reputation-3vm.py')))
    root = runner['QA'].resolve(strict=True)
    require(args.output.resolve().parent == root, 'output directory')
    names = {}

    def report(path):
        require(path.resolve(strict=True).parent == root and path.name not in names, 'unexpected report')
        raw = path.read_bytes()
        names[path.name] = hashlib.sha256(raw).hexdigest()
        return json.loads(raw)

    require(runner['same_inputs'](), 'bundle changed')
    hashes = {name: runner['sha'](path) for name, path in runner['PATHS'].items()}
    require(all(hashes[key] == digest for key,digest in runner['EXPECTED_FIXED'].items()), 'snapshot changed')
    sys.path.insert(0,str(runner['REPO']/'scripts'))
    rotation=runpy.run_path(str(runner['REPO']/'scripts/prepare-native-workspace-test.py'))['password_module']()
    with zipfile.ZipFile(runner['PANEL']/'omni.ja') as image:
        require(image.read('moz-src/browser/components/abouttor/PasswordRotation.sys.mjs') == rotation,
                'different password module in Linux')
        for name in ('WorkspaceRecords.sys.mjs','NativeWorkspaceShell.sys.mjs','AccountRecordsFrame.js',
                     'WorkspaceRecordsFrame.js','VoiceSession.sys.mjs'):
            require(image.read('moz-src/browser/components/abouttor/'+name) ==
                    (runner['REPO']/'browser/tor-browser/native'/name).read_bytes(), 'outdated '+name)

    nodes = {'node1','node2','node3'}
    matrix = {}
    for path in args.network:
        row = report(path)
        target = row['receiverNode']
        require(target in nodes and target not in matrix, 'duplicate or invalid receiver')
        require(row['sourceSha256'] == hashes, 'different network build')
        fields(row, 'accepted testOnly cleanup inputsUnchanged tmpfsOnly syntheticOwnerAndIntro syntheticReturnRoute')
        fields(row, 'userProfile productEnabled realUserUILock systemTorChanged tokenSharedWithCoordinator senderTlsAndSigningPrivateKeysShared', False)
        fields(row['receiver'], 'signedIntros signedReputation twoSignedStatements sameIdentity receiverRestarted '
               'sameSyntheticPassword wrongPasswordRejected storedIntrosReadable bothReceiptsVisibleAfterLogin '
               'accountButtonRelockedAfterRestart lockedClaimRejected legacyWriteRejected ownedChildrenClosed '
               'nativePanelLockIPC atomicCAS ackSameLease noPlaintextCardsOrIntrosInMainDb '
               'passwordChangedWithSameIdentity previousPasswordRejected rotatedPasswordAccepted verifiedAfterPasswordRestart '
               'protectedRename protectedRenamePersisted nativeRoutesAfterLogin nativeRoutesAfterEdit '
               'nativeRoutesAfterPassword nativeRoutesClosedOnLock')
        require(row['receiver']['nativePrompts']==3,'native dialogs missing')
        senders = row['checks']
        require(set(senders) == nodes-{target}, 'wrong senders')
        for check in senders.values():
            fields(check, 'independentGeckoSender ownTorTlsAck tokenNotSharedWithCoordinator')
        matrix[target] = sorted(senders)

    linux = report(args.linux)
    fields(linux, 'accepted cleanup testOnly')
    fields(linux, 'userProfile installed systemTorChanged', False)
    fields(linux['observation']['checks'], 'legacyAndUngesturedWritesBlocked accountLockClickWaitsForStop '
           'reopenedAccount realProfileClickAndOwnedTorExit realPanicClick restart passwordChangedWithSameIdentity ordinaryRename')
    require(linux['observation']['checks']['nativePrompts']==3,'Linux dialog missing')
    zip_match = match_zip_time(runner['PANEL']/'omni.ja',linux['sha256']['omni.ja'])
    for name,digest in linux['sha256'].items():
        if name == 'omni.ja':
            continue
        require(digest == hashes.get(name, '') or
                (name == 'ubuntu-policy-panel-guest.py' and digest == runner['sha'](Path(__file__).with_name(name))),
                'different Linux panel '+name)
    actions=report(args.edits)
    fields(actions,'accepted cleanup testOnly')
    fields(actions,'userProfile systemTorChanged installed',False)
    fields(actions['observation'],'ok')
    fields(actions['observation']['checks'],'trust mark approve revoke remove restart secretAndTransfer '
           'singleLogin noSyntheticUnlock fastStaysLocked panicClosed wrongPasswordDenied')
    edit_bundle=runpy.run_path(str(Path(__file__).with_name('verify-policy-panel-node2.py')))['edit_bundle']()
    expected_actions={**linux['sha256'],
        'ubuntu-protected-edit-guest.py':runner['sha'](Path(__file__).with_name('ubuntu-protected-edit-guest.py')),
        'protected-edit-fixture.js':hashlib.sha256(edit_bundle).hexdigest()}
    require(actions['sha256']==expected_actions,'different native edit test assembly')
    windows,secret = report(args.windows),report(args.secret)
    for item in (windows,secret):
        fields(item,'cleanupComplete')
        fields(item['checks'],'realAccountIPC reopenedInNewProcess')
        fields(item['checks'],'productModified',False)
        require(item['sourceBuildBeforeSha256'] and
                item['sourceBuildBeforeSha256'] == item['sourceBuildAfterSha256'] == windows['sourceBuildBeforeSha256'],
                'Windows source changed')
        for name in ('AccountRecordsFrame.js','WorkspaceRecords.sys.mjs'):
            path = runner['REPO']/'browser/tor-browser/native'/name
            require(item['sourceFilesSha256'][str(path)] == runner['sha'](path), 'Windows source mismatch')
    fields(windows['checks'],'preservesLegacy earlyWriteBlocked panicBlockedWrite noGestureBlocked sessionLocked')
    fields(secret['checks'],'ownedOfflineTorExitedBeforeReply oldClaimRevoked wrongPasswordRejected '
           'realPasswordDialogTested newPasswordOpenedSameSecret previousPasswordRefused '
           'savedSecretVerified legacyWriteBlocked noTestSecretInMainDb protectedRenamePersisted automaticVaultOnBothLogins')
    rotation_hash=hashlib.sha256(rotation).hexdigest()
    require(secret['checks']['rotationModuleSha256']==rotation_hash,'different password module in Windows')
    fields(secret['checks'],'internet',False)
    result = dict(testOnly=True, productEnabled=False, network='Ubuntu Tor + mTLS', sendersByReceiver=matrix,
                  deliveries=sum(map(len,matrix.values())), bothReceiptsVisibleAfterLogin=True,
                  passwordModuleSha256=rotation_hash, verifiedAfterPasswordRestart=sorted(matrix),
                  windowsPasswordDialog=True, windowsNewPasswordOpenedSameSecret=True, previousPasswordRejected=True,
                  protectedRenameAfterRestart=sorted(matrix)+['Windows offline'],ordinaryRenameUbuntu=True,
                  node2ConfirmedActions=['trust','mark','approve','revoke','remove'],
                  singleLoginVerified=sorted(matrix)+['Windows offline'], nativeRoutesVerifiedPerLogin=2,
                  nativeRoutesAfterEditAndPassword=sorted(matrix), nativeRoutesClosedOnLock=sorted(matrix),
                  fastStaysLocked=True, panicClosed=True, wrongPasswordDenied=True, noSyntheticUnlock=True,
                  node2TransferredContactAndRating=True,node2RetainedSecretAfterEdits=True,
                  linuxAccountButtonWaitedForStop=True, windowsOfflineTorStopped=True, windowsInternetTested=False,
                  syntheticAccounts=True, syntheticRouteProvisioning=True, reportSha256=names,linuxPanelComparison=zip_match)
    with args.output.open('x',encoding='utf-8') as output:
        json.dump(result,output,indent=2,sort_keys=True)


if __name__ == '__main__':
    main()
