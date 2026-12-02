"""Сопоставление синтетического слова между участниками по последовательности пакетов."""
import argparse
import base64
import json
from pathlib import Path
from difflib import SequenceMatcher


def tokens(word):
    data = base64.b64decode(word["packets"], validate=True)
    if len(data) % 12:
        raise ValueError("Повреждён идентификатор пакета")
    return [data[i:i+12] for i in range(0,len(data),12)]


def match_packets(played, captured):
    target = tokens(played)
    hits = []
    for candidate in captured:
        if candidate["word"] != played["word"]:
            continue
        source = tokens(candidate)
        block = SequenceMatcher(None, source, target, autojunk=False).find_longest_match()
        if block.size >= 6 and len(set(source[block.a:block.a+block.size])) >= 5:
            hits.append((block.size, min(len(source),len(target)), candidate))
    hits.sort(key=lambda hit:-hit[0])
    if not hits or hits[0][0] < .75*hits[0][1] or len(hits)>1 and hits[1][0] >= hits[0][0]/2:
        return None
    size, limit, candidate = hits[0]
    return {"samePackets":size, "shorterSpan":limit, "sender":candidate}


def acoustic(parts):
    if len(parts)!=3:
        return {"recognized":False}
    starts = [p["start"] for p in parts]
    minimum = min(p["score"] for p in parts)
    return {"minScore":minimum, "spreadMs":round(1000*(max(starts)-min(starts))),
            "recognized":minimum>=.70 and max(starts)-min(starts)<=.08}


def check_pair(speaker, sender):
    monitor = speaker["timeline"]["play"]
    captured = sender["timeline"]["capture"]
    result = []
    for played in monitor:
        failed = next((p for p in speaker["incomplete"] if p["word"]==played["word"]
                       and abs(p["seconds"]-played["monitorSeconds"])<.05),None)
        matched = match_packets(played,captured)
        row = {"word":played["word"], "speakerSeconds":played["monitorSeconds"],
               "outputPassed":failed is None,"decoder":acoustic(played["nativeParts"]),
               "wireMatched":matched is not None, "arrivalGap":played["arrivalGap"],
               "writeGap":played["writeGap"], "leastCoverage":played["leastCoverage"]}
        if failed:
            row["speakerParts"]=failed["parts"]
            row["speakerLateTailMs"]=failed.get("lateTailMs")
        if matched:
            item = matched["sender"]
            mic_failed = any(p["word"]==item["word"] and abs(p["seconds"]-item["monitorSeconds"])<.05
                             for p in sender["localMicrophone"]["incomplete"])
            row.update(microphonePassed=not mic_failed, senderSeconds=item["monitorSeconds"],
                       captured=acoustic(item["nativeParts"]),captureGap=item["captureGap"],
                       samePackets=matched["samePackets"],shorterSpan=matched["shorterSpan"],
                       sentGap=item.get("sentGap"), sentMatches=item["sentMatches"])
        result.append(row)
    return result


def call_report(data):
    groups = {name:dict(phases) for name,phases in data["phases"].items()}
    for phase in ("regions","screenOnly","control"):
        for endpoint, row in data.get(phase,{}).items():
            groups[endpoint][phase] = row
    report = {}
    for receiver,sender in (("node1","Ubuntu"),("Ubuntu","node1")):
        report[receiver] = {}
        for phase in groups[receiver].keys() & groups[sender].keys():
            speaker = groups[receiver][phase]["speech"]
            microphone = groups[sender][phase]["speech"]
            report[receiver][phase] = {"words":check_pair(speaker,microphone),
                    "unmatchedWords":speaker.get("unmatchedWords",[]),"sequenceBreaks":speaker.get("sequenceBreaks"),
                    "completeInterior":speaker.get("completeInterior"),"interiorPhrases":speaker.get("interiorPhrases")}
    return report


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("measurements",type=Path)
    args=parser.parse_args()
    print(json.dumps(call_report(json.loads(args.measurements.read_text(encoding="utf-8"))),indent=2))
