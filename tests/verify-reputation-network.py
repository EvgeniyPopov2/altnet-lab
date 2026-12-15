"""Verify signed reputation through the native UI on three isolated Ubuntu nodes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
from pathlib import Path
import runpy
import secrets
import time

HERE=Path(__file__).resolve().parent
mesh=runpy.run_path(str(HERE/"verify-identity-mesh.py"))
CID="bafybeigdyrzt5sfp7udm7hu76uh7y26nf3uyhfiikvcdp63prcxm26fwh4"
CID_DURING_CALL="bafybeihdwdcefgh4dqkjv67uzcmw7ojee6xedzdetojuzjevtenxquvyku"


def wait(fn,predicate,label,timeout=180):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        value=fn()
        if predicate(value):return value
        time.sleep(1)
    raise AssertionError(label)


def run(args):
    config=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    overlays=json.loads(args.overlays.read_text(encoding="utf-8"))
    assert set(overlays)=={"node1","node2","node3"}
    args.out.mkdir(parents=True,exist_ok=False)
    checks={}
    report={"schema":"altnet-reputation-native-three-node-v1","syntheticProfiles":True,
            "actualNativeUserActivation":True,"network":"Yggdrasil","checks":checks,"accepted":False}
    with ExitStack() as stack:
        nodes=[]
        for name in ("node1","node2","node3"):
            via=nodes[0].ssh.get_transport() if name=="node3" and config[name].get("privateHost") else None
            endpoint=mesh["Endpoint"](name,{"authTimeout":160,"bannerTimeout":60,**config[name]},via)
            stack.callback(endpoint.close)
            endpoint.ssh.get_transport().set_keepalive(15)
            endpoint.start("/opt/altnet-browser/altnet-browser",contact_air=True,overlay=overlays[name])
            nodes.append(endpoint)
            print(name,"isolated client started",flush=True)
        a,b,c=nodes
        passwords={ep.name:secrets.token_urlsafe(24) for ep in nodes}
        def provision(ep):
            result=mesh["provision"](ep,"Тест "+ep.name,passwords[ep.name])
            print(ep.name,"test profile registered",flush=True)
            return result
        with ThreadPoolExecutor(max_workers=3) as pool:
            ids=list(pool.map(provision,nodes))
        assert len(set(ids))==3
        # Share only the fast test profiles with one another, after independent fingerprint checks.
        cards=[ep.cmd("export") for ep in nodes]
        for i,ep in enumerate(nodes):
            for j in range(len(nodes)):
                if i!=j:
                    assert ep.cmd("trust",token=cards[j],expected=ids[j],wrong=ids[i])
                    print(ep.name,"verified",nodes[j].name,flush=True)
        wait(lambda:a.cmd("reputation_network_ready",contact=ids[1]),bool,"node1 to node2 route")
        wait(lambda:c.cmd("reputation_network_ready",contact=ids[1]),bool,"node3 to node2 route")
        for ep in nodes:
            assert ep.cmd("reputation_network_count")==0
        checks["verifiedContacts"]=True
        print("verified contacts ready",flush=True)
        # A document queued while B is closed must arrive when B comes back.
        a.cmd("reputation_set",profile="fast",cid=CID,label="Материал A",mark="trusted")
        print("first local mark saved",flush=True)
        b.cmd("offline")
        print("recipient client stopped",flush=True)
        assert a.cmd("reputation_network_send",label="Материал A",contact=ids[1])
        print("first document queued",flush=True)
        wait(lambda:a.cmd("reputation_network_delivery"),lambda states:"pending" in states,"pending delivery while client offline")
        print("pending status verified",flush=True)
        assert b.cmd("online")
        assert b.cmd("unlock",password=passwords[b.name])==ids[1]
        print("recipient client reopened",flush=True)
        wait(lambda:b.cmd("reputation_network_count"),lambda count:count==1,"node2 received while offline")
        print("first document stored",flush=True)
        assert b.cmd("reputation_network_summary",cid=CID)=={"trusted":1,"caution":0,"blocked":0}
        print("first signature counted",flush=True)
        wait(lambda:a.cmd("reputation_network_delivery"),lambda states:"accepted" in states,"durable delivery ACK")
        checks["offlineRetryAndVerifiedSignature"]=True
        checks["durableDeliveryAcknowledged"]=True
        print("offline delivery verified",flush=True)
        old_graph=a.cmd("reputation_capture_graph",label="Материал A")
        assert old_graph.startswith("alt://reputation-graph/v2/") and len(old_graph)<=60000
        # A's two documents are the same signed object, so B counts one root once.
        assert a.cmd("reputation_network_send",label="Материал A",contact=ids[1])
        time.sleep(5)
        assert b.cmd("reputation_network_count")==1
        assert b.cmd("reputation_network_summary",cid=CID)=={"trusted":1,"caution":0,"blocked":0}
        checks["duplicateCountedOnce"]=True
        print("duplicate handling verified",flush=True)
        # A v2 update extends the authenticated history, and a withdrawal
        # remains durable after a restart. No old score may be counted.
        a.cmd("reputation_set",profile="fast",cid=CID,label="Материал A",mark="caution")
        assert a.cmd("reputation_network_send",label="Материал A",contact=ids[1])
        wait(lambda:b.cmd("reputation_network_count"),lambda count:count==2,"updated history")
        assert b.cmd("reputation_network_summary",cid=CID)=={"trusted":0,"caution":1,"blocked":0}
        assert a.cmd("reputation_network_send",label="Материал A",contact=ids[1],withdraw=True)
        wait(lambda:b.cmd("reputation_network_count"),lambda count:count==3,"withdrawn history")
        assert b.cmd("reputation_network_summary",cid=CID)=={"trusted":0,"caution":0,"blocked":0}
        checks["changeAndWithdrawal"]=True
        assert a.cmd("reputation_replay_graph",contact=ids[1],token=old_graph)
        time.sleep(8)
        assert b.cmd("reputation_network_count")==3
        assert b.cmd("reputation_network_summary",cid=CID)=={"trusted":0,"caution":0,"blocked":0}
        checks["oldGraphReplaySuppressed"]=True
        c.cmd("reputation_set",profile="fast",cid=CID,label="Материал C",mark="caution")
        assert c.cmd("reputation_network_send",label="Материал C",contact=ids[1])
        wait(lambda:b.cmd("reputation_network_count"),lambda count:count==4,"node3 signed mark")
        assert b.cmd("reputation_network_summary",cid=CID)=={"trusted":0,"caution":1,"blocked":0}
        checks["distinctRootsCounted"]=True
        print("independent signed votes verified",flush=True)
        b.cmd("restart")
        assert b.cmd("unlock",password=passwords[b.name])==ids[1]
        wait(lambda:b.cmd("reputation_network_count"),lambda count:count==4,"durable inbox")
        assert b.cmd("reputation_network_summary",cid=CID)=={"trusted":0,"caution":1,"blocked":0}
        checks["restartRetainsVerifiedDocuments"]=True
        print("verified documents persisted across restart",flush=True)
        # A third authenticated participant sends a fresh signed mark while A
        # and B have an established real native room. The visible reputation
        # count is read under the dialog; no fake voice session is injected.
        c.cmd("reputation_set",profile="fast",cid=CID_DURING_CALL,label="Материал во время звонка",mark="trusted")
        assert b.cmd("reputation_network_count")==4
        a.cmd("air_server")
        a.cmd("airclick",selector='[data-air-contact="'+ids[1]+'"]')
        a.cmd("airclick",selector='[data-air-action="create"]')
        wait(lambda:b.cmd("airview"),lambda state:state["phase"]=="invited","voice invitation")
        b.cmd("airclick",selector='[data-air-action="accept"]')
        for ep in (a,b):
            wait(lambda:ep.cmd("airview"),lambda state:state["phase"]=="connected","voice room connected")
        room=a.cmd("air_room")
        assert b.cmd("air_room")==room
        print("native voice room connected",flush=True)
        workers={ep.name:ep.cmd("air_workers") for ep in (a,b)}
        assert all(workers.values())
        assert c.cmd("reputation_network_send",label="Материал во время звонка",contact=ids[1])
        wait(lambda:b.cmd("reputation_network_raw_count"),lambda count:count==5,"mark received during voice room")
        for ep in (a,b):
            state=ep.cmd("airview")
            assert state["phase"]=="connected" and ep.cmd("air_room")==room and ep.cmd("air_workers")==workers[ep.name]
        checks["activeVoiceSessionPreservedOnInboundSave"]=True
        a.cmd("airclick",selector='[data-air-action="leave"]')
        if b.cmd("airview")["phase"]!="closed": b.cmd("airclick",selector='[data-air-action="leave"]')
        assert b.cmd("reputation_network_summary",cid=CID_DURING_CALL)=={"trusted":1,"caution":0,"blocked":0}
        print("real voice session retained after inbound mark",flush=True)
        report["accepted"]=all(checks.values())
    (args.out/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connections",type=Path)
    parser.add_argument("overlays",type=Path)
    parser.add_argument("out",type=Path)
    run(parser.parse_args())
