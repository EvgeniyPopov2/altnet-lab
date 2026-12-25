import {describe,it,expect} from "vitest";
import {cinemaAir} from "./cinemaAir";

describe("Повторный вход в обсуждение",()=>{
  it("ожидание списка не выдаёт доступа и прекращается после отзыва",()=>{
    const cancel=cinemaAir.expectRoster("зал","ведущий");
    try{
      expect(cinemaAir.waitingFor("зал","ведущий")).toBe(true);
      expect(cinemaAir.waitingFor("зал","другой")).toBe(false);
      expect(cinemaAir.waitingFor("другой","ведущий")).toBe(false);
      expect(cinemaAir.policy()).toBeUndefined();
    }finally{cancel();}
    expect(cinemaAir.waitingFor("зал","ведущий")).toBe(false);
  });
  it("подтверждённый состав имеет приоритет, прошлый экран не снимает новое ожидание",()=>{
    const expired=cinemaAir.expectRoster("старый","ведущий");
    const cancel=cinemaAir.expectRoster("новый","ведущий");
    expired();
    expect(cinemaAir.waitingFor("новый","ведущий")).toBe(true);
    const policy={key:"новый",host:"ведущий",seats:{"ведущий":3,"зритель":0}};
    const clear=cinemaAir.bind(policy);
    try{
      expect(cinemaAir.waitingFor("новый","ведущий")).toBe(false);
      expect(cinemaAir.policy()).toEqual(policy);
    }finally{cancel();clear();}
    expect(cinemaAir.policy()).toBeUndefined();
  });
});
