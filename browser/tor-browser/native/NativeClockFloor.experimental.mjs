/* Test-only native clock floor. The process owns the SQLite connection and
 * trusted clock callback; no page may set either value. This detects a local
 * clock rollback relative to the retained floor, but NOT rollback of the
 * database together with the floor. Supply a separate dedicated storage
 * database: otherwise an account transaction rollback can also roll back a
 * newly observed time. No product or external time anchor. */
export function createTestNativeClockFloor({storage,clock}) {
  if(!storage||typeof storage.createStatement!=='function'||typeof storage.executeSimpleSQL!=='function'||typeof clock!=='function')throw Error('clock unavailable');
  storage.executeSimpleSQL('CREATE TABLE IF NOT EXISTS anon_clock_floor_qa (slot INTEGER PRIMARY KEY CHECK(slot=1), floor INTEGER NOT NULL)');
  return Object.freeze({
    now(){
      const current=clock();if(!Number.isSafeInteger(current)||current<0)throw Error('clock unavailable');
      // One SQLite statement works both standalone and inside the account CAS.
      const stmt=storage.createStatement('INSERT INTO anon_clock_floor_qa(slot,floor) VALUES(1,:floor) ON CONFLICT(slot) DO UPDATE SET floor=excluded.floor WHERE excluded.floor>=anon_clock_floor_qa.floor');
      try{stmt.params.floor=current;stmt.execute();if(storage.affectedRows!==1)throw Error('clock moved backwards');}
      finally{stmt.finalize();}
      return current;
    },
  });
}
