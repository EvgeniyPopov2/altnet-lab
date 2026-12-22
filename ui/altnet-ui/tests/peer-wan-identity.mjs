// Одноразовая учётная запись стенда. Канал ввода и вывода принадлежит
// только координатору. Пароль, корневые и личные ключи из процесса не выходят.
import {createInterface} from "node:readline";
import {createHash, randomBytes} from "node:crypto";
import {strict as assert} from "node:assert";
import {airCard, createAccount, fastSyncKeys, inspectInvitation} from "../src/core/identity/account";

const {session}=await createAccount({name:"Ветер",callsign:"Ветер",fastName:"Маяк",
  fastCallsign:"Маяк",deviceName:"Ubuntu",password:randomBytes(24).toString("base64url")});
const send=value=>process.stdout.write(JSON.stringify(value)+"\n");
const hash=(raw)=>createHash("sha256").update(raw).digest("hex");
send(session.deviceIds.fast);
let own,me;
for await(const line of createInterface({input:process.stdin})){
  const request=JSON.parse(line);
  if(!own){
    own=await airCard(session,request);
    const self=await inspectInvitation(own,"fast");
    me={...request,id:self.id,name:self.callsign};
    send({own,me,sync:await fastSyncKeys(session,[]),contacts:[],versions:[]});
  }else{
    const peer=await inspectInvitation(request.card,"fast");
    assert.ok(peer.air && peer.id!==me.id);
    assert.equal(peer.air.address,request.address);
    assert.equal(hash(Buffer.from(peer.air.certificate,"base64")),request.pin);
    if(request.owner)assert.equal(peer.id,request.owner);
    const sync=await fastSyncKeys(session,[peer]);
    assert.equal(sync.peers.length,1);
    // В испытании лично доверяем только пригласившему после сверки кода.
    sync.peers[0].entryTrust=request.owner?"trusted":"verified";
    sync.peers[0].since=Math.floor(Date.now()/1000);
    send({own,me,sync,contacts:[{...peer.air,id:peer.id,name:peer.callsign}],
      versions:[{device:peer.air.device,hash:hash(request.card)}]});
    break;
  }
}
