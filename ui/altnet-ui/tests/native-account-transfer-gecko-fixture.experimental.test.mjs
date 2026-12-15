import {it,expect} from 'vitest';
import {DatabaseSync} from 'node:sqlite';
import {makeTransfer,importTransfer,verifyReopen} from '../../../tests/gecko-native-transfer-fixture.mjs';
function memory(){const raw=new DatabaseSync(':memory:');return {raw,storage:{executeSimpleSQL:sql=>raw.exec(sql),createStatement(sql){const stmt=raw.prepare(sql),params={};let row;
 const args=()=>Object.fromEntries(Object.entries(params).map(([k,v])=>[':'+k,v]));return {params,execute:()=>stmt.run(args()),executeStep:()=>{row=stmt.get(args());return !!row;},get row(){return row;},finalize(){}};}}};}
it('runs synthetic Gecko fixture on SQLite-compatible adapter',async()=>{
 const source=memory(),target=memory();try{
  const prepared=await makeTransfer(source.storage);
  const result=await importTransfer(source.storage,target.storage,prepared.envelope,prepared.key,prepared.identity);
  expect(result.atomicImport).toBe(true);expect(result.revocationRolledBack).toBe(true);
  const reopened=await verifyReopen(target.storage,prepared.identity);expect(reopened.sameIdentity).toBe(true);expect(reopened.torSecretReadable).toBe(true);
 }finally{source.raw.close();target.raw.close();}
},30000);
