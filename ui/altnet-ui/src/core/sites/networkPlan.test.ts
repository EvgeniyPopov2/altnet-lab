import {expect,it} from "vitest";
import {budgetFrom,effectiveLimit,resourceFrom,resourcePause,anytime,inWindow,noActivity,observe,scheduleFrom} from "./networkPlan";

it("проверяет все дни недели, полные сутки и полуоткрытые интервалы UTC",()=>{
  const monday={...anytime,days:1,enabled:true,start:120,end:180};
  for(let day=0;day<7;day++){
    const rule={...monday,days:1<<day};
    for(const minute of [119,120,179,180]){
      const date=new Date(Date.UTC(2026,11,14+day,0,minute));
      expect(inWindow(rule,date)).toBe(minute>=120&&minute<180);
      expect(inWindow({...rule,end:120},date)).toBe(true);
      expect(inWindow({...rule,days:1<<((day+1)%7)},date)).toBe(false);
    }
  }
  expect(inWindow(anytime,new Date("2026-12-20T23:59Z"))).toBe(true);
});

it("относит ночь с воскресенья на понедельник к дню начала",()=>{
  const night={...anytime,days:64,enabled:true,start:1380,end:90};
  for(const [date,expected] of [["13T22:59",false],["13T23:00",true],["14T01:29",true],
    ["14T01:30",false],["14T23:30",false]] as const){
    expect(inWindow(night,new Date("2026-12-"+date+"Z"))).toBe(expected);
  }
});

it("читает старые настройки, отклоняет повреждённые и не сохраняет посторонние поля",()=>{
  expect(scheduleFrom(undefined)).toEqual(anytime);
  expect(scheduleFrom({...anytime,metadata:"x"})).toEqual(anytime);
  for(const patch of [{days:0},{days:128},{days:1.5},{start:-1},{end:1440},
    {start:"30"},{enabled:1},{sharingPaused:null}]){
    expect(()=>scheduleFrom({...anytime,...patch})).toThrow();
  }
});

it("считает оба направления по времени, переживает перезапуск, удаляет старые отсчёты",()=>{
  const a=observe(noActivity(),{time:1000,incoming:1000,outgoing:500});
  const b=observe(a,{time:3000,incoming:1400,outgoing:700});
  expect(b.points).toEqual([{time:3000,incoming:200,outgoing:100}]);
  expect(observe(b,{time:2000,incoming:1,outgoing:1})).toBe(b);
  const c=observe(b,{time:4000,incoming:20,outgoing:710});
  expect(c.total).toEqual({incoming:1420,outgoing:710});
  expect(c.points.at(-1)).toEqual({time:4000,incoming:20,outgoing:10});
  const d=observe(c,{time:66000,incoming:10020,outgoing:5000});
  expect(d.points).toHaveLength(0);
  expect(d.total).toEqual({incoming:11420,outgoing:5000});
});


it("не повышает ручной предел, разбирает только допустимые локальные измерения",()=>{
  const data={cpu:90,battery:null,draining:null,free:400,link:"stable",flags:["cpu"],limit:1024,hold:false,full:false};
  const r=resourceFrom({...data,secret:"x"});
  expect(r).toEqual(data);
  expect(effectiveLimit(128,r)).toBe(128);
  expect(effectiveLimit(2048,r)).toBe(1024);
  expect(effectiveLimit(0,r)).toBe(1024);
  expect(effectiveLimit(0,null)).toBe(0);
  expect(resourcePause(resourceFrom({...data,full:true}))).toBe(true);
  for(const patch of [{cpu:-1},{free:NaN},{limit:1337},{link:"address"},{flags:["id"]},{hold:1},{battery:109}]){
    expect(()=>resourceFrom({...data,...patch})).toThrow();
  }
});


it("разбирает месячную квоту и датчики без подстановки температуры при отсутствии датчика",()=>{
  const budget={month:"2026-12",limitMiB:1500,received:123,sent:45,serial:4,blocked:false,mode:"auto"};
  const data={ram:4022,available:817,temp:null,cores:4,weak:true,budget,
    cpu:40,battery:null,draining:null,free:1333,link:"stable",flags:["eco"],limit:512,hold:false,full:false};
  expect(resourceFrom(data)).toEqual(data);
  expect(resourceFrom({...data,temp:73.5})?.temp).toBe(73.5);
  for(const x of [{temp:NaN},{temp:-20},{available:4023},{weak:2}]){
    expect(()=>resourceFrom({...data,...x})).toThrow();
  }
  for(const x of [{month:"2026-00"},{limitMiB:8388609},{serial:-1},{received:1.2},{sent:"5"},{blocked:"yes"},{mode:"full"}]){
    expect(()=>budgetFrom({...budget,...x})).toThrow();
  }
});
