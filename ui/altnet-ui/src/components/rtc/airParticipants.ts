export type AirParticipant = {
  id: string;
  name: string;
  label?: string;
  callsign?: string;
  muted?: boolean;
  audioStream?: MediaStream;
};

export const roomParticipants: AirParticipant[] = [
  { id:"me", name:"Вы", callsign:"me" },
  { id:"alice", name:"Алиса", callsign:"maya" },
  { id:"boris", name:"Борис", callsign:"leo", muted:true },
  { id:"mod", name:"Модератор", callsign:"studio-main" },
];
