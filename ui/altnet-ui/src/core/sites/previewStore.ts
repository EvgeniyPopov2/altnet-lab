// The preview namespace is unreachable through keyFor. Only automatic network
// reads enter it. CID, insertion time and size live in the IDB key so eviction
// never needs to deserialize a CAR or trust a list of deletion targets.
export const PREVIEW="altnet-browse-v1";
export const PREVIEW_AGE=7*86400000;
const PREVIEW_LIMIT=96*1024*1024;

export function previewRange(ranges:typeof IDBKeyRange,profile:string,cid?:string){
  const prefix=cid?[PREVIEW,profile,cid]:[PREVIEW,profile];
  return ranges.bound(prefix,[...prefix,[]]);
}
export function previewBatch(ranges:typeof IDBKeyRange,store:IDBObjectStore,
  item:{op:"preview"|"sweep";key:string;value?:ArrayBuffer}, results:unknown[]){
  const insert=item.op==="preview";
  const parts=/^profile:(anon|fast):(b[a-z2-7]{58})$/.exec(item.key);
  const profile=insert?parts?.[1]:item.key;
  if((profile!=="anon" && profile!=="fast") || (insert && (!(item.value instanceof ArrayBuffer) ||
      !item.value!.byteLength || item.value!.byteLength>72*1024*1024)))throw Error();
  const keys=store.getAllKeys(previewRange(ranges,profile));
  keys.onsuccess=()=>{
    const now=Date.now();
    let bytes=0,count=0,removed=0;
    if(insert){
      bytes=item.value!.byteLength;
      count=1;
    }
    // Keep newest entries first until either bound is reached.
    const rows=keys.result.filter(Array.isArray) as [string,string,string,number,number][];
    for(const key of rows.sort((a,b)=>b[3]-a[3])){
      const [, ,cid,stamp,size]=key;
      if(key.length!==5 || !Number.isSafeInteger(stamp) || !Number.isSafeInteger(size) || size<=0)continue;
      if((insert && cid===parts![2]) || now-stamp>=PREVIEW_AGE || count>=32 || bytes+size>PREVIEW_LIMIT){
        store.delete(key);
        removed++;
      }else{
        bytes+=size;
        count++;
      }
    }
    if(insert)store.put(item.value,[PREVIEW,profile,parts![2],now,item.value!.byteLength]);
    results[0]={bytes,count,removed};
  };
}
