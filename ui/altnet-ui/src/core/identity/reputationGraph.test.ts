import {describe,expect,it} from "vitest";
import {reputationGraphBundle,validateReputationEvents} from "./reputationGraph";

describe("Пределы истории сетевой оценки",()=>{
  it("явно отказывает при слишком большой истории и не изменяет исходный массив",async()=>{
    const stored={anon:[],fast:["alt://reputation/v2/"+"a".repeat(39000),"alt://reputation/v2/"+"b".repeat(39000)]};
    const before=structuredClone(stored);
    expect(await validateReputationEvents(stored)).toEqual(before);
    expect(()=>reputationGraphBundle(stored.fast)).toThrow(/слишком велика/);
    expect(stored).toEqual(before);
  });
});
