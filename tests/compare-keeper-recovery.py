"""Воспроизводимое сравнение таймеров двух версий. Сеть и диски не меняются."""
import json
from pathlib import Path
import runpy
import statistics
import sys


def replay(watch_type,lanes,start,duration):
    # Первая роль пропала надолго. Последняя временами не отвечает.
    # Отсчёт начинается с первого опроса. Задержка сети не моделируется.
    watch=watch_type()
    plan=dict(lane=lanes,hashes=[None]*lanes)
    now=polls=0
    while now<=600:
        polls+=1
        live=set(range(1,lanes))
        if start<=now<start+duration:
            live.remove(lanes-1)
            if lanes==6:live.remove(lanes-2)
        decision=watch.observe(plan,live,False,now)
        if decision is not None:
            assert decision==0 and now>=60 and len(live)>=lanes-(1 if lanes==3 else 2)
            return now,polls
        assert watch.due>now
        now=watch.due
    raise AssertionError("Нет решения после окончания временного сбоя")


def compare(before,after):
    result=[]
    for lanes in (3,6):
        # Одинаковые для обеих версий моменты начала и длительности отказов.
        samples=[(start,duration) for start in range(0,81,5) for duration in range(5,91,5)]
        pairs=[[replay(cls,lanes,s,d) for cls in (before,after)] for s,d in samples]
        data=[]
        for i in (0,1):
            times=sorted(row[i][0] for row in pairs)
            data.append(dict(meanSeconds=round(statistics.mean(times),2),
                             p95Seconds=times[(95*len(times)-1)//100],
                             meanPolls=round(statistics.mean(row[i][1] for row in pairs),2)))
        result.append(dict(lanes=lanes,trials=len(samples),before=data[0],after=data[1],
                           faster=sum(a[0]>b[0] for a,b in pairs),slower=sum(a[0]<b[0] for a,b in pairs)))
    return result


if __name__=="__main__":
    if not __debug__ or len(sys.argv)!=3:raise SystemExit("Укажите прежнюю и текущую версии keeper_service.py")
    print(json.dumps(compare(*(runpy.run_path(str(Path(f)))["Watch"] for f in sys.argv[1:]))))
