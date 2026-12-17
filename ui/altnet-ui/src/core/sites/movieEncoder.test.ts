import {beforeEach, expect, it, vi} from "vitest";
import {encodeMovie} from "./movieEncoder";
import {MAX_FILM} from "./film";

const batch=vi.hoisted(()=>vi.fn());
vi.mock("../nativeWorkspaceRecords",()=>({workspaceRecords:()=>({linuxSites:true,batch})}));
beforeEach(()=>batch.mockReset().mockResolvedValue([]));

const block=2*1024*1024;
const file=(size=16,name="confidential.mp4")=>{
  const data=new Uint8Array(size);
  if(size>=16) data.set(/webm$/i.test(name)?[26,69,223,163]:[0,0,0,16,102,116,121,112]);
  return new File([data],name);
};
const data=(size:number)=>[new ArrayBuffer(size)];
const ops=()=>batch.mock.calls.map(([,rows])=>rows[0].op);
const prepare=(ctrl=new AbortController())=>encodeMovie(file(),"auto","anon",50,vi.fn(),ctrl.signal);
function start() {
  return batch.mockResolvedValueOnce([{ready:true}]).mockResolvedValueOnce([{received:16}]);
}

it("starts during the gesture, transfers bounded chunks and never publishes or sends the file name",async()=>{
  const notice=vi.fn();
  batch.mockResolvedValueOnce([{ready:true}])
    .mockResolvedValueOnce([{received:block}]).mockResolvedValueOnce([{received:3}])
    .mockResolvedValueOnce([{levels:[360,720,1080],completed:1,progress:35,sizes:[]}])
    .mockResolvedValueOnce([{levels:[360,720,1080],completed:3,progress:99,sizes:[1,3,block+1]}])
    .mockResolvedValueOnce(data(1)).mockResolvedValueOnce(data(3))
    .mockResolvedValueOnce(data(block)).mockResolvedValueOnce(data(1));
  const result=encodeMovie(file(block+3),"auto","fast",2*MAX_FILM,notice,new AbortController().signal);
  expect(ops()).toEqual(["start"]);
  expect(batch.mock.calls[0][1][0].value).toEqual({size:block+3,container:"mp4",profile:"fast",ceiling:1080,budget:MAX_FILM});
  expect((await result).map(f=>[f.name,f.size,f.type])).toEqual([
    ["altnet-360.webm",1,"video/webm"],["altnet-720.webm",3,"video/webm"],["altnet-1080.webm",block+1,"video/webm"]]);
  expect(ops()).toEqual(["start","put","put","status","status","read","read","read","read","cancel"]);
  expect(batch.mock.calls.every(([name])=>name==="movie-encoder")).toBe(true);
  expect(new Set(batch.mock.calls.map(([,rows])=>rows[0].key)).size).toBe(1);
  expect(notice).toHaveBeenCalledWith(expect.stringContaining("720p"),expect.any(Number));
  expect(notice).toHaveBeenLastCalledWith(expect.any(String),90);
});

it("respects a manual ceiling and drops a lower resolution that costs more bytes",async()=>{
  start().mockResolvedValueOnce([{levels:[360,720],completed:2,progress:99,sizes:[4,3]}])
    .mockResolvedValueOnce(data(4)).mockResolvedValueOnce(data(3));
  const versions=await encodeMovie(file(16,"clip.WEBM"),"720","anon",10,vi.fn(),new AbortController().signal);
  expect(batch.mock.calls[0][1][0].value).toEqual({size:16,container:"webm",profile:"anon",ceiling:720,budget:10});
  expect(versions.map(f=>f.name)).toEqual(["altnet-720.webm"]);
});

it("cancels the worker once when stopped during upload",async()=>{
  const controller=new AbortController();
  batch.mockResolvedValueOnce([{ready:true}]).mockImplementationOnce(async()=>{
    controller.abort();
    return [{received:3}];
  });
  await expect(prepare(controller)).rejects.toMatchObject({name:"AbortError"});
  expect(ops()).toEqual(["start","put","cancel"]);
});

it("does not pass mismatched content to the local encoder",async()=>{
  batch.mockResolvedValueOnce([{ready:true}]);
  await expect(encodeMovie(new File(["not a video!"],"clip.webm"),"360","fast",50,vi.fn(),new AbortController().signal)).rejects.toThrow();
  expect(ops()).toEqual(["start","cancel"]);
});

it("rejects empty or unsupported inputs before opening a worker",async()=>{
  for(const src of [file(0),file(3,"clip.m3u8")])
    await expect(encodeMovie(src,"360","fast",50,vi.fn(),new AbortController().signal)).rejects.toThrow("WebM");
  expect(batch).not.toHaveBeenCalled();
});

it.each([["space","квоте"],["tools","изоляция"],["decode","прочитать"]])("explains %s and releases the worker",async(error,message)=>{
  batch.mockResolvedValueOnce([{error}]);
  await expect(prepare()).rejects.toThrow(message);
  expect(ops()).toEqual(["start","cancel"]);
});

it("показывает работающие версии и суммарный прогресс, читает в порядке разрешений",async()=>{
  const notice=vi.fn();
  const levels=[360,720,1080];
  start().mockResolvedValueOnce([{levels,completed:0,progress:15,overall:10,active:[360,1080],sizes:[]}])
    .mockResolvedValueOnce([{levels,completed:2,progress:80,overall:93,active:[720],sizes:[]}])
    .mockResolvedValueOnce([{levels,completed:3,progress:99,sizes:[1,2,3]}])
    .mockResolvedValueOnce(data(1)).mockResolvedValueOnce(data(2)).mockResolvedValueOnce(data(3));
  const result=await encodeMovie(file(),"auto","anon",50,notice,new AbortController().signal);
  expect(notice).toHaveBeenCalledWith("Готовим 360p и 1080p · готово 0 из 3",17);
  expect(notice).toHaveBeenCalledWith("Готовим 720p · готово 2 из 3",76);
  expect(result.map(f=>f.size)).toEqual([1,2,3]);
});

it.each([
  {levels:[360,720],sizes:[],completed:0,active:[360,360],overall:2},
  {levels:[360,720],sizes:[],completed:0,active:[1080],overall:2},
  {levels:[360,720],sizes:[],completed:0,active:[720],overall:NaN},
  {levels:[360,720],sizes:[],completed:1,active:[360,720],overall:50},
  {levels:[360],sizes:[],completed:1},
  {levels:[],sizes:[3],completed:1},
  {levels:[360],sizes:[0],completed:1},
  {levels:[360,720],sizes:[9,42],completed:2},
  {levels:[360],sizes:[3],completed:0},
  {levels:[360],sizes:[3,4],completed:1}
])("never reads an invalid or oversized result %j",async row=>{
  start().mockResolvedValueOnce([{...row,progress:99}]);
  await expect(prepare()).rejects.toThrow("прервано");
  expect(ops()).toEqual(["start","put","status","cancel"]);
});

it("discards truncated output",async()=>{
  start().mockResolvedValueOnce([{levels:[360],sizes:[10],completed:1,progress:99}]).mockResolvedValueOnce(data(9));
  await expect(prepare()).rejects.toThrow("прервано");
  expect(ops().at(-1)).toBe("cancel");
});
