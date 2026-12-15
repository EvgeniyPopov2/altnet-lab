import type { ReputationMark } from "../../core/identity/reputation";

export const marks: Record<ReputationMark,string> = {
  trusted:"Доверяю", caution:"Осторожно", blocked:"Избегать",
};
