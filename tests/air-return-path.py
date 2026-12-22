"""Изоляция интерфейсов Эфира и прав зрителя. Запускать в Linux."""
from unittest.mock import patch,AsyncMock,Mock
import os,json,asyncio
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"))
import contact_air as air
from types import SimpleNamespace
device="c"*64
host=dict(id="d"*64,address="200::2")
def link(name,ip):
 return dict(ifname=name,addr_info=[dict(local=ip,scope="global")])
def sample(rows):
 with patch.object(air.subprocess,'check_output',return_value=json.dumps(rows)),patch.object(air,'tunnel',return_value=True):
  return air.mesh_paths()
first=link("tun0","200::1")
spare=link("altair0","200::10")
assert __debug__
os.environ.pop("ALTNET_AIR_RESERVE_DEVICE",None)
assert sample([first])==(('tun0','200::1'),None)
try:sample([first,spare])
except ValueError:pass
else:raise AssertionError
with patch.dict(os.environ,ALTNET_AIR_RESERVE_DEVICE=device):
 assert sample([first,spare])==(('tun0','200::1'),('altair0','200::10'))
 assert sample([first,link("altair0","200::1")])[1] is None
 for rows in ([spare],[first,spare,link("tun1","200::5")]):
  try:sample(rows)
  except ValueError:pass
  else:raise AssertionError
 for v in ("127.0.0.1","::1","fc00::1"):
  try:row=sample([first,link("altair0",v)])
  except ValueError:continue
  assert row[1] is None
async def check():
 for allowed,part,address,needle in [(True,"guard","200::10",True),(False,"guard","200::10",False),
       (True,"control","200::10",False),(True,"listen-video","200::10",True),(True,"random","200::10",False)]:
  network=SimpleNamespace(accepts_return=lambda who,a:allowed,serve=AsyncMock())
  net=SimpleNamespace(active="sample",network=network)
  lobby=SimpleNamespace(live=net,known={host["id"]:(host,b"abc")},guests=set())
  packet=dict(dist=1,live="sample",part=part)
  ssl=Mock()
  ssl.getpeercert.return_value=b"abc"
  writer=Mock()
  writer.get_extra_info=lambda k:ssl if k=="ssl_object" else (address,0)
  with patch.object(air,"read_packet",AsyncMock(return_value=packet)):
   await air.Lobby.receive(lobby,None,writer)
  assert bool(network.serve.await_count)==needle
  assert not lobby.guests and writer.close.called
asyncio.run(check())
print("OK")
