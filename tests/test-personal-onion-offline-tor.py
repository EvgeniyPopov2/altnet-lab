"""Exercise the complete owner with offline Tor, no network or user data."""
import base64
import os
from pathlib import Path
import runpy
import tempfile
import time

fixture=runpy.run_path(str(Path(__file__).with_name('verify-personal-onion-real.py')))
api=fixture['api']
with tempfile.TemporaryDirectory(prefix='alt-offline-test-',dir='/dev/shm') as tmp:
    generator=fixture['TestTor'](Path(tmp)/'generator',offline=True)
    server=fixture['TestTor'](Path(tmp)/'server',offline=True)
    service=None
    try:
        until=time.monotonic()+30
        while not (generator.control_ready() and server.control_ready()):
            if time.monotonic()>until:raise TimeoutError('offline control did not start')
            time.sleep(.1)
        public=base64.b32encode(os.urandom(32)).rstrip(b'=')
        saved=[];closed=[]
        def persist(host,key,auth):
            if saved:return saved[0]==(host,key,auth)
            saved.append((host,key,auth));return True
        service=api['PersonalOnion'](server.controller,public,persist,lambda:True,lambda:closed.append(True),
                                     offline_controller=generator.controller)
        host,key,auth=saved[0];assert service.host==host
        service.close();assert service.closed and service.listener.fileno()==-1
        service=api['PersonalOnion'](server.controller,public,persist,lambda:True,lambda:closed.append(True),
                                     offline_controller=generator.controller,private_key=key,expected_host=host)
        assert service.host==host and len(saved)==1
        service.close();assert closed==[True,True]
        print('Offline Tor generated, published offline and restored the same onion key; no network enabled')
    finally:
        if service:service.close()
        generator.close();server.close()
