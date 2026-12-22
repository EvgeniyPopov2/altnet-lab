"""Раздача прямого эфира по проверенным соединениям быстрого профиля."""
import asyncio
import hashlib
import ipaddress
import json
import re
import secrets
import socket
import struct
import sys
import time
from collections import deque

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

ROOTS, MAX_DEPTH, AUDIENCE = 4, 5, 256
AUDIO = 5
CAPS = (0, 2, 4)
ROTATE = 300
# Поколение ключа, дорожка, номер кадра, метка захвата, опорный кадр, длина.
HEADER = struct.Struct("!IBQIBI")
DOMAIN = b"AltNet/live/1\0"
MAX_FRAME = 96*1024
RESERVE_INTERVAL = 5.


def require(ok):
    if not ok:
        raise ValueError("Недопустимый пакет трансляции.")


def identifier(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def reference(token, who):
    # Отправляем одноразовую метку соседа. По ней можно опознать уже известный
    # контакт, но чужая карточка и постоянный ID через сеть не передаются.
    return hashlib.sha256(DOMAIN+bytes.fromhex(token+who)).hexdigest()


def assignment(config):
    edge = config["edge"]
    wire = dict(config, edge=[reference(edge[1], edge[0]), edge[1]] if edge else None,
                children={reference(token, uid):[token, mask]
                          for uid, (token, mask) in config["children"].items()})
    if "backup" in config:
        backup = config["backup"]
        wire["backup"] = [reference(backup[1],backup[0]),backup[1]] if backup else None
        wire["warm"] = {reference(ticket,name):ticket for name,ticket in config["warm"].items()}
    if config.get("parallel"):
        parent, ticket = config["parallel"]
        wire["parallel"] = [reference(ticket,parent),ticket]
    return wire


def integer(value, maximum):
    return type(value) is int and 0 <= value <= maximum


class ControlLink:
    """Один диалог поверх двух закреплённых TLS-соединений.

    Первичный поток сохраняет прежний формат. На страховочном перед каждым
    сообщением идёт его номер в том же диалоге. Повтор не продлевает ожидание.
    """
    def __init__(self, reader, writer, send, budget, current):
        self.send_primary, self.budget, self.current = send, budget, current
        self.writers, self.readers = {}, {}
        self.sent = self.received = 0
        self.pending = {}
        self.changed = asyncio.Event()
        self.closed = self.used = False
        self.ticket = None
        self.last_main = 0.
        self.main_replies = 0
        self.split_route = False
        self.connecting = None
        self.add(False,reader,writer)

    def add(self, guard, reader, writer):
        require(not self.closed and guard not in self.writers and (not guard or not self.used))
        self.used |= guard
        self.writers[guard] = writer
        self.readers[guard] = asyncio.create_task(self.pump(guard,reader))
        return self.readers[guard]

    def dual(self):
        return len(self.writers)==2

    def drop(self, guard):
        if guard not in self.writers:
            return
        task = self.readers.pop(guard)
        if task is not asyncio.current_task():
            task.cancel()
        self.writers.pop(guard).close()
        if not self.writers:
            self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.connecting and self.connecting is not asyncio.current_task():
            self.connecting.cancel()
        for guard in list(self.writers):
            self.drop(guard)
        self.pending.clear()
        self.changed.set()

    async def pump(self, guard, reader):
        serial = 0
        behind = None
        try:
            while not self.closed:
                if guard:
                    number = int.from_bytes(await reader.readexactly(8),"big")
                    require(number and (not serial or number==serial+1))
                    serial = number
                else:
                    serial += 1
                size = int.from_bytes(await reader.readexactly(4),"big")
                require(0<size<=4096)
                body = await reader.readexactly(size)
                if self.closed or self.readers.get(guard) is not asyncio.current_task():
                    return
                if guard and self.dual() and self.budget.download:
                    if not await self.budget.debit(size+12,False) and self.dual():
                        return
                    if self.closed or self.readers.get(guard) is not asyncio.current_task():
                        return
                # При срочном переключении быстрая линия иногда обгоняет
                # вторую на несколько ответов. Устаревшие копии выбрасываем
                # сразу. Они не подтверждают маршрут и не продлевают допуск.
                if serial+2<self.received:
                    now = time.monotonic()
                    if behind is None:
                        behind = now
                    if not self.split_route or serial+8<self.received or now-behind>3:
                        return
                    continue
                behind = None
                require(serial<=self.received+2)
                # Зритель отвечает только на уже отправленные назначения.
                if not self.budget.download:
                    require(serial<=self.sent)
                if not guard:
                    now = time.monotonic()
                    if now-self.last_main>4:
                        self.main_replies = 0
                    self.main_replies = min(3,self.main_replies+1)
                    self.last_main = now
                if serial<=self.received:
                    continue
                require(self.pending.setdefault(serial,body)==body)
                if self.received+1 in self.pending:
                    self.changed.set()
        except (OSError, EOFError):
            pass
        except Exception:
            # Нарушение формата не маскируем как потерю сети.
            self.close()
        finally:
            self.drop(guard)

    async def receive(self):
        await asyncio.wait_for(self.changed.wait(),6)
        require(not self.closed and self.current())
        self.received += 1
        value = json.loads(self.pending.pop(self.received))
        require(isinstance(value,dict))
        if self.received+1 not in self.pending:
            self.changed.clear()
        return value

    async def send(self, value):
        self.sent += 1
        data = json.dumps(value,ensure_ascii=False,separators=(",",":")).encode()
        require(0<len(data)<=4096)
        frame = len(data).to_bytes(4,"big")+data
        if self.dual() and not self.budget.download and not await self.budget.debit(len(frame)+8,True):
            # Ограничение относится только к дублированию.
            if self.dual():
                self.drop(True)
        require(not self.closed and self.current())
        if not self.used:
            return await self.send_primary(self.writers[False],value)
        for guard,writer in list(self.writers.items()):
            try:
                # Не ждём drain зависшего сокета. Ограничиваем его очередь.
                if getattr(writer,'transport',None) and writer.transport.get_write_buffer_size()+len(frame)+8>16384:
                    self.drop(guard)
                    continue
                writer.write((self.sent.to_bytes(8,"big") if guard else b"")+frame)
            except (OSError,RuntimeError):
                self.drop(guard)
        require(not self.closed)


async def message(reader):
    if isinstance(reader,ControlLink):
        return await reader.receive()
    async def read():
        size = int.from_bytes(await reader.readexactly(4), "big")
        require(0 < size <= 4096)
        value = json.loads(await reader.readexactly(size))
        require(isinstance(value, dict))
        return value
    return await asyncio.wait_for(read(), 6)


def plan(root, members, avoid, previous=None, prepared=None, twins=None):
    """Учитываем квоту и отдаём приоритет подтверждённой работающей ветви."""
    previous, prepared = previous or {}, prepared or {}
    routes, depth, used = {}, {root:0}, {root:0}
    # Считаем отдельно загрузку выхода и общей ветви у ведущего.
    # Новому зрителю сразу резервируем долю, не ждём первого отчёта.
    branch, load, traffic = {}, {}, {}
    volunteers = []
    ranks = {k:m.grade for k,m in members.items()}
    for who in sorted(members, key=lambda uid: (-bool(members[uid].slots),
                      -ranks[uid] if members[uid].slots else 0, -members[uid].slots)):
        node = members[who]
        if not node.slots and not node.view:
            continue
        candidates = [p for p in volunteers if depth[p] < MAX_DEPTH
                      and used[p] < members[p].slots and (who, p) not in avoid]
        prior = previous.get(who)
        spare = prepared.get(who)
        if spare and prior and ((who,prior) in avoid or (prior != root and
                (prior not in members or not members[prior].slots))) and (
                spare in candidates or (spare == root and used[root] < ROOTS)):
            parent = spare
        elif prior==root and node.keep_return and used[root]<ROOTS:
            # Освобождение прежнего слота не доказывает, что зритель
            # снова принимает данные по первому туннелю.
            parent = root
        elif prior in candidates and ((twins and who in twins) or
                (not node.maximum and node.adaptive and node.fps and node.hearing)):
            # Битрейт низкой ступени не измеряет пропускную способность.
            # При работающих дорожках меняем ветвь по потере, устойчивому
            # росту задержки или отзыву слота, но не по рейтингу соседа.
            parent = prior
        elif node.slots and used[root] < ROOTS:
            parent = root
        elif candidates:
            def priority(p):
                slots = members[p].slots
                group = branch[p]
                # При близкой оценке сначала задействуем независимую ветвь.
                # Слабая/экономичная ветвь не равна полноценному помощнику.
                busy = .6*used[p]/slots + .4*load[p]/slots
                cost = busy + .45*traffic[group]/members[group].slots
                return (depth[p], ranks[p]==0, cost-ranks[p]-(1.2 if p==prior else 0))
            parent = min(candidates, key=priority)
        elif used[root] < ROOTS:
            parent = root
        else:
            continue
        routes[who] = parent
        if parent == root:
            branch[who] = who
            traffic[who] = 0.
        else:
            branch[who] = branch[parent]
            # Не даём завышенному отчёту одного получателя вытеснить остальных.
            weight = min(3., max(.25, node.kbps/680)) if node.kbps else 1.
            load[parent] += weight
            traffic[branch[parent]] += weight
        load[who] = 0.
        used[parent] += 1
        used[who] = 0
        depth[who] = depth[parent]+1
        if node.slots:
            volunteers.append(who)
    return routes


def alternatives(root, members, routes, avoid, active, former, twins=None):
    # Резерв занимает свободное место заранее. Приоритет у верхних ветвей.
    depth, used, branch = {root:0}, {root:0}, {root:root}
    for who, parent in routes.items():
        branch[who] = who if parent == root else branch[parent]
        depth[who] = depth[parent]+1
        used[who] = 0
        if who in active:
            used[parent] += 1
    twins = twins or {}
    for parent,_ in twins.values():
        used[parent] += 1
    free = {k:m.slots-used[k] for k,m in members.items()
            if k in active and m.adaptive and m.slots > used[k] and m.grade > 0}
    free[root] = ROOTS-used[root]
    result = {}
    for who, parent in routes.items():
        if who not in active or not members[who].adaptive:
            continue
        candidates = [p for p in free if free[p] and p != parent and depth[p] < depth[who]
                      and (who,p) not in avoid and (who not in twins or p!=twins[who][0])]
        if not candidates:
            continue
        leader = min(candidates, key=lambda p:(branch[p] == branch[who], former.get(who) != p,
                     p == root, -members[p].grade if p != root else 0, -free[p]))
        result[who] = leader
        free[leader] -= 1
    return result


def parallel_paths(root, members, routes, avoid, needed, previous):
    """Только конечные зрители и два разных помощника первого уровня.
    Сначала размещаем все обычные ветви. Дублирование не вытесняет их.
    """
    used = {root:0, **dict.fromkeys(routes,0)}
    for child,parent in routes.items():
        if needed[child]:
            used[parent] += 1
    helpers = [i for i,p in routes.items() if p==root and members[i].adaptive]
    paths = {}
    for who,parent in routes.items():
        m = members[who]
        if not (m.parallel and m.view and not m.maximum and parent in helpers):
            continue
        def eligible(p):
            if p==parent or (who,p) in avoid or used[p]>=members[p].slots:
                return False
            if not needed[p] and used[root]>=ROOTS:
                return False
            # При падении оценки новую нагрузку не добавляем. Уже работающая
            # одиночная выдача остаётся в пределах сокращённой квоты.
            return members[p].grade>0 or previous.get(who,[None])[0]==p
        choices = [p for p in helpers if eligible(p)]
        if not choices:
            continue
        prior = previous.get(who)
        other = min(choices,key=lambda p:(not prior or prior[0]!=p,
                    not bool(needed[p] & needed[who]), -members[p].grade, used[p]))
        if not needed[other]:
            used[root] += 1
        used[other] += 1
        needed[other] |= needed[who]
        # Билет пассивного резерва не даёт разрешения на передачу.
        paths[who] = prior if prior and prior[0]==other else [other,secrets.token_hex(32)]
    return paths


def masks(routes, selected):
    """Одна копия нужной ступени качества на всё поддерево."""
    needed = {who:1 << selected[who] if who in selected else 0 for who in routes}
    for child in reversed(routes):
        parent = routes[child]
        if parent in needed:
            needed[parent] |= needed[child]
    return needed


# Восемь чередующихся позиций. Номер подписан ведущим, пакет не меняется.
FULL = 255


def position(number):
    return 1 << ((number*5) % 8)


class TransitTrend:
    """Рост минимальной задержки в последовательных окнах, часы не синхронизируем."""
    def __init__(self):
        self.bins = deque(maxlen=4)
        self.history = deque(maxlen=5)
        self.last = None
        self.growth = 0.

    def observe(self, now, source):
        if self.last is not None and (now-self.last > .65 or source <= self.previous):
            self.bins.clear()
            self.history.clear()
            self.growth = 0.
        self.last, self.previous = now, source
        delta = now-source
        if not self.bins or now-self.bins[-1][0] >= .24:
            if len(self.bins) == 4:
                # Один поздний пакет, пакетная доставка и постоянный RTT
                # не образуют устойчивого наклона нижней границы.
                a,b,c,d = (v for _,v in self.bins)
                self.growth = d-a if min(b-a,c-b,d-c) >= .008 else 0.
                self.history.append(self.growth)
            self.bins.append((now,delta))
        else:
            t,value = self.bins[-1]
            self.bins[-1] = (t,min(value,delta))

    def rising(self, now, threshold):
        return self.last is not None and now-self.last <= .50 and self.growth >= threshold

    def confirmed(self, now, threshold, windows=3):
        # Повторный опрос не подтверждает рост. Нужны ещё два закрытых
        # окна и отсутствие разгрузки в уже поступающих пакетах.
        return (self.rising(now,threshold) and len(self.history)>=windows
                and min(list(self.history)[-windows:])>=threshold
                and self.bins[-1][1]>=self.bins[-2][1])


class RouteTrend:
    """Только локальные времена уже проверенных пакетов одного билета."""
    def __init__(self):
        self.audio, self.video = TransitTrend(), TransitTrend()
        self.voice_at = None

    def observe(self, now, fields):
        _,track,number,stamp,_,size = fields
        if track == AUDIO:
            self.voice_at = now
        if track != AUDIO:
            self.video.observe(now,stamp/1000)
        elif size:
            self.audio.observe(now,number*.020)
        elif self.audio.last is not None:
            # Пустые блоки идут реже 50 Гц, не принимаем паузу в речи за затор.
            self.audio = TransitTrend()

    def receiving(self, now):
        return (self.voice_at is not None and now-self.voice_at<.65 and
                self.video.last is not None and now-self.video.last<1.5)

    def warning(self, now):
        # По одному только звуку более пологий рост подтверждаем дольше.
        # Интервалы захвата видео колеблются даже при плавном росте очереди.
        return (self.audio.confirmed(now,.10) or self.audio.confirmed(now,.045,5) or
                (self.audio.confirmed(now,.045) and self.video.confirmed(now,.045)) or
                (self.audio.last is None and self.video.confirmed(now,.13)) or
                self.video.confirmed(now,.18))


class VideoSplit:
    """Сначала расширяем выдачу нового пути, затем сокращаем старый."""
    def __init__(self, tickets):
        self.tickets = tickets
        self.issued = self.goal = (FULL,FULL)
        self.review = 0.

    def choose(self, now, first, second):
        # Пока обе стороны не подтвердили применённые назначения, не сужаем
        # ни одну. Переход может дать повтор, но не пропущенную позицию.
        if (first[0],second[0]) != self.issued:
            return self.issued
        if self.issued != self.goal:
            self.issued = self.goal
        elif now >= self.review:
            a,b = first[1],second[1]
            # Стоимость пути растёт с задержкой, очередью и перегрузкой.
            # Даже слабый путь продолжает получать пробы и все опорные кадры.
            width = max(1,min(7,round(8*b/(a+b))))
            if self.goal != (FULL,FULL):
                old = self.goal[0].bit_count()
                width = max(old-2,min(old+2,width))
            mask = (1 << width)-1
            self.goal = mask,FULL ^ mask
            expanded = tuple(x|y for x,y in zip(self.issued,self.goal))
            self.issued = self.goal if expanded==self.issued else expanded
            self.review = now+4
        return self.issued


class PendingLayer:
    """Первый кадр новой ступени иногда обгоняет назначение по каналу управления."""
    def __init__(self):
        self.clear()

    def clear(self):
        self.frames = []
        self.size = 0
        self.ticket = None
        self.expires = 0.

    def keep(self, token, record, fields, last, now):
        # Вызывается только после Receiver.verify. Храним одну непрерывную
        # зашифрованную серию, без дешифрования и повторного приёма в счётчик.
        if fields[4]:
            self.clear()
            self.ticket = token
            self.expires = now+.30
        elif not self.frames:
            return
        elif (fields[:2]!=self.frames[-1][1][:2] or
              fields[2]!=self.frames[-1][1][2]+1):
            self.clear()
            return
        if (token!=self.ticket or now>self.expires or len(self.frames)>=8
                or self.size+len(record)>128*1024):
            self.clear()
            return
        self.frames.append((record,fields,last))
        self.size += len(record)

    def take(self, edge, epoch, level, now):
        frames = self.frames
        valid = (frames and edge and self.ticket==edge[1] and now<=self.expires
                 and frames[0][1][:2]==(epoch,level))
        self.clear()
        return frames if valid else []


class VideoMerge:
    """Проверенные, но ещё не раскодированные кадры одной ступени и эпохи."""
    def __init__(self, network):
        self.net = network
        self.pool = {}
        self.size = 0
        self.timer = None
        self.reordered = self.expired = 0

    def clear(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        self.pool.clear()
        self.size = 0

    def expire(self):
        if self.pool:
            self.expired += len(self.pool)
            self.net.need_key = True
        self.clear()

    def accept(self, record, fields, now):
        net = self.net
        epoch,track,number,_,key,_ = fields
        last = net.rx.last[track]
        if number<=last or number in self.pool:
            return False
        if key:
            # Новый опорный кадр не зависит от пропущенной части старой цепочки.
            for n in list(self.pool):
                if n<number:
                    self.size -= len(self.pool.pop(n)[0])
        elif net.need_key:
            return True
        elif number!=last+1:
            if len(self.pool)>=12 or self.size+len(record)>256*1024 or number-last>32:
                self.expire()
                net.need_key = True
                return True
            self.pool[number] = record,fields
            self.size += len(record)
            if not self.timer:
                self.timer = asyncio.get_running_loop().call_later(.24,self.expire)
            return True
        while True:
            require(net.rx.epoch==epoch and net.selected==track)
            net.present(record,fields,last,now)
            net.rx.last[track] = last = number
            if net.need_key:
                self.clear()
                break
            number += 1
            if number not in self.pool:
                break
            record,fields = self.pool.pop(number)
            self.size -= len(record)
            self.reordered += 1
        if not self.pool:
            self.clear()
        return True


class Source:
    def __init__(self, context):
        self.context = context
        self.signer = Ed25519PrivateKey.generate()
        self.public = self.signer.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
        self.epoch = 0
        self.numbers = [0]*6
        self.rotate()

    def rotate(self):
        self.epoch += 1
        self.key = secrets.token_bytes(32)
        self.aead = ChaCha20Poly1305(self.key)
        self.next = time.monotonic()+ROTATE

    def seal(self, track, stamp, keyframe, data):
        # Ключ меняется вместе с составом. Счётчики дорожек не сбрасываются.
        self.numbers[track] += 1
        n = self.numbers[track]
        header = HEADER.pack(self.epoch, track, n, stamp, keyframe, len(data))
        ciphertext = self.aead.encrypt(struct.pack("!IQ", track, n), data, self.context+header)
        body = header+ciphertext
        return body+self.signer.sign(self.context+body)


class Receiver:
    def __init__(self, context, public, floor):
        self.context = context
        self.public = public
        self.verifier = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public))
        self.epoch = 0
        self.aead = None
        self.floor = tuple(floor)
        self.last = list(floor)
        self.changed = asyncio.Event()

    def install(self, epoch, key):
        require(self.epoch < epoch <= 0xffffffff)
        self.aead = ChaCha20Poly1305(bytes.fromhex(key)) if key is not None else None
        self.epoch = epoch
        self.changed.set()
        self.changed = asyncio.Event()

    def verify(self, record, fields, lane=None, *, defer=False):
        epoch, track, number, _, _, _ = fields
        require(track <= AUDIO and number > 0)
        self.verifier.verify(record[-64:], self.context+record[:-64])
        # Контрольный ответ может обогнать ранее отправленный пакет. Не
        # воспроизводим и не пересылаем его, но сохраняем живое соединение.
        if epoch < self.epoch or number <= self.floor[track]:
            return False
        require(epoch == self.epoch)
        if lane is not None:
            # Строгий порядок внутри каждого выданного билета. Поздняя копия
            # с другого пути подтверждается только после проверки подписи.
            require(number > lane[track])
            lane[track] = number
            if number <= self.last[track]:
                return False
        require(number > self.last[track])
        if defer:
            require(lane is not None and track!=AUDIO)
        else:
            self.last[track] = number
        return True

    def open(self, record, fields):
        epoch, track, number, _, _, _ = fields
        require(self.aead is not None and epoch == self.epoch)
        return self.aead.decrypt(struct.pack("!IQ", track, number),
                                 record[HEADER.size:-64], self.context+record[:HEADER.size])


class Delivery:
    """Скорость подтверждённых пакетов и сбои за короткое окно. Только в памяти."""
    def __init__(self):
        self.rate = self.lag = 0.
        self.since = None
        self.bytes = 0
        self.failures = deque(maxlen=8)
        self.until = 0.

    def ack(self, now, size, delay):
        if self.since is None or now > self.until:
            self.since, self.bytes = now, 0
            self.rate = self.lag = 0.
        self.until = now+12
        self.bytes += size
        self.lag = self.lag*.85+delay*.15
        if now-self.since >= 1:
            rate = self.bytes*8/(now-self.since)
            self.rate = self.rate*.65+rate*.35 if self.rate else rate
            self.bytes, self.since = 0, now

    def score(self, now):
        failures = sum(t > now-40 for t in self.failures)
        if failures >= 2:
            return 0
        if now > self.until or not self.rate:
            return 1 if failures else 2
        if self.lag > .35 or self.rate < 90000:
            return 0
        if failures or self.lag > .16 or self.rate < 350000:
            return 1
        return 3 if self.rate >= 900000 and self.lag < .10 else 2


class Allowance:
    """Локальное решение. Ведущий узнаёт только доступные места и класс готовности."""
    def __init__(self, lobby, maximum, view, download=False, optional=False):
        self.download = download
        self.optional = optional or download
        copies = getattr(getattr(lobby, "sync", None), "copies", None)
        self.window = getattr(copies, "window", None)
        if self.window and (self.window.anonymous or self.window.token != lobby.me["id"]):
            self.window = None
        self.maximum, self.view = maximum, view
        self.slots = self.grade = 0
        self.reason = ""
        self.poll = self.valid = 0.
        self.credit = [0,0]
        self.month = None
        self.lock = asyncio.Lock()

    def hold(self, reason):
        self.slots = self.grade = 0
        self.reason = reason

    async def sample(self, now):
        if not self.maximum or now < self.poll:
            return
        self.poll = now+1.5
        w = self.window
        if not w:
            return self.hold("policy")
        try:
            await w.probe()
            await w.require_budget(upload=not self.download)
            g = w.resources
            row = g.budget
            if row["month"] != self.month:
                self.month = row["month"]
                self.credit = [0,0]
            self.valid = now+4
            if g.low or g.empty:
                return self.hold("battery")
            if not w.allows(not self.download):
                return self.hold("policy")
            if row["blocked"]:
                return self.hold("traffic")
            left = []
            for name, used in (("sendMiB",row["sent"]), ("receiveMiB",row["received"]),
                               ("limitMiB",row["sent"]+row["received"])):
                if row.get(name):
                    left.append(row[name]*1048576-used)
            budget = min(left, default=2**53)
            if self.optional and (budget < 32*1048576 or g.draining or g.hot or g.warm
                                  or g.tight_ram or g.economical()):
                return self.hold("economy")
            if budget < 262144:
                return self.hold("traffic")
            slots, grade, reason = self.maximum, 3, ""
            if g.draining or g.hot or g.warm or g.tight_ram or g.economical():
                slots, grade, reason = min(slots,2), 2, "economy"
            if g.draining and g.battery is not None and g.battery <= 40:
                slots, grade, reason = 1, 1, "economy"
            if budget < 32*1048576:
                slots, grade, reason = 1, 1, "traffic"
            self.slots, self.grade, self.reason = slots, grade, reason
        except (OSError, ValueError, TypeError, KeyError):
            self.hold("traffic")

    def allowed(self):
        return bool(self.slots and time.monotonic() < self.valid and self.window.allows(not self.download))

    async def debit(self, size, upload):
        # Один общий счётчик сетевого центра. Атомарно резервируем небольшие
        # порции до записи пакета, без файловой операции на каждый кадр Opus.
        async with self.lock:
            if not self.allowed():
                self.hold("policy" if self.slots else self.reason)
                return False
            if self.credit[upload] < size:
                amount = max(65536, size-self.credit[upload])
                try:
                    await self.window.debit(amount, upload)
                except (OSError, ValueError, TypeError):
                    self.hold("traffic")
                    return False
                self.credit[upload] += amount
            self.credit[upload] -= size
            return self.allowed()


class Reservation:
    def __init__(self, token):
        self.token = token
        self.tasks = {}
        self.promoted = asyncio.Event()

    def close(self):
        for task in self.tasks.values():
            task.cancel()
        self.tasks.clear()


class Member:
    def __init__(self, slots, view, limit, task, viewer):
        self.slots, self.view, self.task = slots, view, task
        self.link = None
        self.return_ip = None
        self.cadence = deque(maxlen=3)
        self.keep_return = False
        self.promoted_at = None
        self.quality = viewer(limit)
        self.change = asyncio.Event()
        self.priority = asyncio.Event()
        self.change.set()
        self.config = None
        self.fps = self.kbps = 0
        self.hearing = False
        self.delayed = {}
        self.maximum = slots
        self.adaptive = False
        self.grade = 2
        self.ready = None
        self.better = 0.
        self.distant = False
        self.parallel = False
        self.mirror = False
        self.paired = None
        self.stripes = None
        self.probes = None
        self.probed_at = 0.
        self.warning = None
        self.hold_until = 0.
        self.start_until = 0.
        self.reserve_failures = 0
        self.reserve_since = None

    def watch_return(self, now, promoted=False):
        if promoted and self.return_ip and self.link:
            self.link.main_replies = 0
            self.promoted_at = now
        if self.promoted_at is not None:
            link = self.link
            # До возврата трёх новых ответов по основной ветви одно
            # истечение таймера не отнимает работающую выдачу у ведущего.
            if (not link or link.closed or True not in link.writers or
                    (now-self.promoted_at>=15 and False in link.writers
                     and link.main_replies>=3 and now-link.last_main<=3)):
                self.promoted_at = None
        self.keep_return = self.promoted_at is not None

    def warmup(self, now, awaiting):
        # На длинном пути первоначальная пачка больших опорных кадров
        # конкурирует с установкой остальных защищённых соединений.
        if self.distant and self.start_until > now and awaiting:
            q = self.quality.quality
            q.level = 4
            q.last_pressure = q.last_change = now
            self.quality.healthy = None
        elif not awaiting:
            self.start_until = 0.

    def reserve_delay(self, now, failed):
        if failed:
            self.reserve_since = None
            self.reserve_failures = min(5,self.reserve_failures+1)
            return min(60,4 << (self.reserve_failures-1))
        if not self.ready:
            self.reserve_since = None
        elif self.reserve_since is None:
            self.reserve_since = now
        elif now-self.reserve_since>=10:
            self.reserve_failures = 0
        return 0.


class AudioWindow:
    """Скользящее окно одной разрешённой ветви. Данные в нём не храним."""
    def __init__(self):
        self.times = deque(maxlen=100)

    def remaining(self, now):
        if len(self.times)<100:
            return 0.
        return max(0.,self.times[0]+1.-now)

    def admit(self, now):
        require(not self.remaining(now))
        self.times.append(now)


class AudioRecovery:
    """Одна пауза чтения после сетевого простоя. Лимит пакетов остаётся прежним."""
    def __init__(self, now):
        self.last = now
        self.until = self.retry = 0.

    def pause(self, now, count, window):
        if now-self.last >= .5 and now >= self.retry:
            self.until = now+1.5
        self.last = now
        if count == 100 and self.retry<=now<self.until and now-window < 1:
            self.until = 0.
            self.retry = now+4
            return window+1.02-now
        return 0.


def tcp_sample(writer):
    """RTT, повторы и очередь ядра только у уже открытого потока Linux."""
    if not sys.platform.startswith("linux") or not hasattr(socket,"TCP_INFO"):
        return None
    try:
        sock = writer.get_extra_info("socket")
        info = sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 148)
        # linux/tcp.h, struct tcp_info. Старые ядра не отдают tcpi_notsent_bytes.
        if not isinstance(info, bytes) or len(info)<104:
            return None
        rtt = struct.unpack_from("=I",info,68)[0]/1e6
        retries = struct.unpack_from("=I",info,100)[0]
        waiting = struct.unpack_from("=I",info,144)[0] if len(info)>=148 else 0
        return rtt,retries,waiting
    except (AttributeError, OSError, ValueError):
        return None


class VideoCredit:
    """Ограничиваем байты в пути, учитывая базовую задержку конкретного соседа."""
    MAX_PENDING = 24

    @classmethod
    def headroom(cls, delay_ms, fps, bitrate, capacity):
        # Пока придёт ответ, в пути окажется примерно RTT × частота кадров.
        # Оставляем два места для разброса задержки и опорного кадра.
        # Частота может почти не меняться при росте битрейта втрое.
        # Нужен также запас по байтам для всплесков размера ключевого кадра.
        return (delay_ms*fps <= (cls.MAX_PENDING-2)*1000 and
                delay_ms*bitrate <= .80*capacity*8000)

    def __init__(self):
        self.pending = deque()
        self.bytes = 0
        # До первого подтверждения вмещаем секунду небольшой ступени.
        # Для крупных кадров по-прежнему действует начальный предел байтов.
        self.limit = 16
        self.capacity = 56*1024
        self.backlog = None
        self.base = None
        self.arrivals = deque(maxlen=32)
        self.tcp = None
        self.sample_after = 0.
        self.last_frame = None
        self.smooth_until = 0.
        self.paced = 0
        self.max_drain = 0.
        self.probe = None
        self.blocked_until = 0.

    def allowance_for(self, now, fps, bitrate):
        # Подтверждения на текущей ступени измеряют её поток, но не
        # свободную полосу. Пробу разрешает только ровная серия ответов
        # на том же сокете. Бюджет хранит числа, без копий кадров в памяти.
        if (now<self.blocked_until or not self.base or len(self.arrivals)<6
                or self.arrivals[-1][0]-self.arrivals[0][0]<.45
                or self.backlog is not None):
            return None
        # На длинном пути ни самый быстрый ACK, ни один опоздавший
        # не представляют всю серию. Сравниваем медиану и верхний дециль,
        # проверяем фактический возраст старейшего запроса в полёте.
        delays = sorted(d for _,_,d in self.arrivals)
        typical = delays[len(delays)//2]
        peak = delays[9*(len(delays)-1)//10]
        if (now-self.arrivals[-1][0]>min(.90,max(.45,typical*.65))
                or self.pending and now-self.pending[0][0]>typical*1.5+.22
                or peak>typical*1.55+.25 or delays[-1]>typical*2+.35):
            return None
        delay = max(typical*1.25+.22,peak+.25)
        limit = int(delay*fps)+6
        capacity = int(delay*bitrate/8)+49152
        if limit<=96 and capacity<=768*1024:
            return limit,capacity

    def select(self, mask):
        if self.probe and mask != self.probe[0]:
            self.probe = None
            self.capacity = min(self.capacity,160*1024)
            self.limit = min(self.limit,self.MAX_PENDING)

    def sample(self, writer, now):
        if now>=self.sample_after:
            self.tcp = tcp_sample(writer)
            self.sample_after = now+.25

    def warmup(self):
        # TLS уже измерил расстояние до соседа. Три кадра при 8 кадрах/с
        # заканчивались задолго до первого подтверждения на длинном пути.
        # Не расширяем исходное окно байтов добровольного ретранслятора.
        delay = self.tcp[0] if self.tcp else 0.
        self.limit = min(16,max(3,2+int(8*delay)))
        self.capacity = 16*1024

    def pause(self, now, frame):
        if not self.last_frame:
            return 0.
        if now>=self.smooth_until and (not self.tcp or self.tcp[0]<.25):
            return 0.
        sent,epoch,track,stamp = self.last_frame
        generation,layer,_,current,_,_ = frame
        if (epoch,track)!=(generation,layer) or not 0<current-stamp<=500:
            return 0.
        # Сокращаем отставание, но не выталкиваем всю очередь одним
        # залпом после пачки ACK. Учитываем время уже проведённое в drain.
        return max(0.,sent+min(.09,(current-stamp)*.00075)-now)

    def allows(self, size):
        return not self.pending or (len(self.pending) < self.limit and
                                    self.bytes+size <= max(self.capacity, size))

    def congested(self, now, queued, stalled):
        # Одна пачка подтверждений после первого оборота ещё не означает
        # перегрузку. Переполнение очереди обрабатывается сразу в enqueue().
        if queued < 5:
            self.backlog = None
        elif self.backlog is None:
            self.backlog = now
        return ((self.backlog is not None and now-self.backlog >= .30)
                or (stalled and self.bytes >= 32000))

    def sent(self, now, size):
        self.pending.append((now, size))
        self.bytes += size

    def ack(self, now):
        require(self.pending)
        sent, amount = self.pending.popleft()
        self.bytes -= amount
        delay = now-sent
        # Минимум за две секунды не видит внезапную остановку. Даже
        # первый поздний ответ растягивает выдачу текущей очереди (12 × 90 мс).
        # Сам по себе он не снижает качество и не меняет маршрут.
        if delay>=.25:
            self.smooth_until = now+1.1
        self.arrivals.append((now,amount,delay))
        while now-self.arrivals[0][0]>2:
            self.arrivals.popleft()
        previous = self.base or delay
        self.base = min(d for _,_,d in self.arrivals)
        # На длинном пути ожидание каждого второго кадра само вызывало
        # переполнение очереди. Максимум 24 подтверждения и 160 КиБ на ветвь.
        self.limit = min(self.MAX_PENDING, max(6, int(36*self.base)+4))
        span = now-self.arrivals[0][0]
        if self.base < .12:
            self.capacity = 160*1024
        elif span >= .45:
            throughput = sum(n for t,n,d in list(self.arrivals)[1:])/span
            self.capacity = min(160*1024,max(32*1024,int(throughput*self.base*1.35)+16384))
        # Смотрим на рост времени в очереди, а не на дальность сети.
        stalled = delay > max(.55, previous*1.55+.18)
        if stalled and self.probe:
            stalled = delay>self.probe[3] or self.backlog is not None
        if stalled:
            self.capacity = min(self.capacity,48*1024)
            self.probe = None
            # Небольшой поток не должен навсегда застревать на 144p из-за
            # разницы минимального и обычного времени подтверждения.
            if self.bytes>=32000 or self.backlog is not None or delay>max(1.,previous*2+.35):
                self.blocked_until = now+3
        elif self.probe:
            _,limit,capacity,_ = self.probe
            self.limit = max(self.limit,limit)
            self.capacity = max(self.capacity,capacity)
        return amount,delay,stalled


class Output:
    """Раздельные ограниченные очереди. Не ждём сеть в цикле захвата."""
    def __init__(self, token, mask, budget=None, delivery=None):
        self.token, self.mask = token, mask
        self.budget, self.delivery = budget, delivery
        self.audio = asyncio.Queue(8)
        self.tail = None
        self.voice_started = False
        self.last_probe = None
        self.distant_audio = False
        self.frames = deque()
        self.ready = asyncio.Event()
        self.wait_key = 31
        self.first_video = True
        self.queued_key = None
        self.size = 0
        self.tasks = {}
        self.closed = False
        self.slow = 0.
        self.cap = 0
        self.share = FULL
        self.layer_share = {}
        self.rtt = self.rate = 0.
        self.video_capacity = 0
        self.flight = None
        self.next_window = None
        self.credit_wait = None
        self.confirmed = 0.
        self.video_sent = self.video_skipped = self.audio_sent = 0
        self.frames_sent = self.frames_skipped = 0

    def remember_voice(self, now, packet):
        if self.tail is None:
            self.tail = deque(maxlen=32)
        self.tail.append((now,packet))

    def last_voice(self, now, epoch):
        # Только уже подписанные блоки одной разрешённой выдачи. Чужая
        # сессия или смена ключа полностью отсекают прежнее содержимое.
        size = 0
        packets = []
        for stamp,packet in reversed(self.tail or ()):
            if (now-stamp>.65 or HEADER.unpack_from(packet)[0]!=epoch
                    or size+len(packet)>8192):
                break
            packets.append(packet)
            size += len(packet)
        return b"".join(reversed(packets))

    def cost(self, now):
        if now-self.confirmed > 5:
            return 5000
        # Короткая оценка по подтверждениям именно этого зрителя.
        backlog = (self.size+2048)/max(4096,self.rate)
        delay = self.rtt+min(.8,backlog)+(.75 if now<self.slow else 0)
        return min(5000,max(10,round(delay*1000)))

    def helper_probe(self, profiles, now):
        # Только полная выдача одной ступени. Не экстраполируем из доли
        # разделённого видео или суммарных ACK нескольких дорожек.
        if (not self.budget or not self.budget.slots or not profiles or not self.flight
                or self.share != FULL or self.mask not in (2,4,8,16)
                or self.closed or self.credit_wait is not None or self.frames
                or not self.rtt or now-self.confirmed > min(1.5,max(.5,self.rtt))
                or self.slow>now or "video" not in self.tasks or "audio" not in self.tasks):
            return None
        target = self.mask.bit_length()-2
        allowance = self.flight.allowance_for(now,*profiles[target][2:])
        if allowance:
            return self.flight,1<<target,now,*allowance

    def select(self, mask):
        if self.mask == mask:
            return
        self.wait_key |= mask & ~self.mask
        self.mask = mask
        if self.flight:
            self.flight.select(mask)
            proposal = self.next_window
            if (proposal and proposal[0] is self.flight and proposal[1]==mask
                    and time.monotonic()-proposal[2]<.5):
                _,_,_,limit,capacity = proposal
                self.flight.probe = mask,limit,capacity,min(3.,max(self.flight.base,self.rtt)*1.6+.28)
                self.flight.limit = max(self.flight.limit,limit)
                self.flight.capacity = max(self.flight.capacity,capacity)
        self.next_window = self.last_probe = None
        self.credit_wait = None
        # Не задерживаем новый опорный кадр за снятыми ступенями качества.
        self.frames = deque(p for p in self.frames if mask & (1 << HEADER.unpack_from(p)[1]))
        self.size = sum(map(len, self.frames))
        if not self.frames:
            self.ready.clear()

    def reset_video(self):
        self.frames.clear()
        self.ready.clear()
        self.size = 0
        self.wait_key = 31
        self.queued_key = None
        self.credit_wait = None

    def begin_video(self, epoch):
        # На первом подключении по повышенному билету ключевой кадр уже
        # может ждать в очереди. Повторное подключение всегда начинает заново.
        reuse = (self.first_video and self.queued_key is not None
                 and time.monotonic()-self.queued_key <= .20 and bool(self.frames)
                 and not self.wait_key & self.mask and self.mask.bit_count()==1
                 and HEADER.unpack_from(self.frames[0])[0]==epoch)
        self.first_video = False
        if not reuse:
            self.reset_video()
        return reuse

    def enqueue(self, record, track, key):
        if track == AUDIO:
            if self.audio.full():
                self.audio.get_nowait()
            self.audio.put_nowait(record)
            self.audio_sent += len(record)
            return
        bit = 1 << track
        if not self.mask & bit:
            return
        share = self.layer_share.get(track,self.share)
        if not key and share!=FULL and not share & position(HEADER.unpack_from(record)[2]):
            self.video_skipped += len(record)
            self.frames_skipped += 1
            return
        if self.credit_wait is not None and len(self.frames)>=2:
            # При остановке подтверждений обычный обработчик ACK молчит.
            # Снижаем нагрузку до переполнения, не переключая звуковую ветвь.
            now = time.monotonic()
            if now-self.credit_wait>=.30:
                self.cap = max(self.cap if self.slow>now else 0,min(4,track+1))
                self.slow = now+1.1
        if key and self.frames and len(record)>=HEADER.size:
            # При задержке отправки независимый кадр заменяет старый хвост
            # только своей ступени. Другие ветви могут ждать свой ключ.
            stamp = HEADER.unpack_from(record)[3]
            if any(h[1]==track and stamp-h[3]>=200 for h in
                   (HEADER.unpack_from(p) for p in self.frames if len(p)>=HEADER.size)):
                self.frames = deque(p for p in self.frames if HEADER.unpack_from(p)[1]!=track)
                self.size = sum(map(len,self.frames))
        if self.size+len(record) > 256*1024 or len(self.frames) >= 12:
            if "video" in self.tasks or not self.delivery:
                self.slow = time.monotonic()+1.1
            self.reset_video()
        if key:
            if not self.frames:
                self.queued_key = time.monotonic()
            self.wait_key &= ~bit
        if self.wait_key & bit:
            return
        self.video_sent += len(record)
        self.frames_sent += 1
        self.frames.append(record)
        self.size += len(record)
        self.ready.set()

    def close(self):
        self.closed = True
        for task in self.tasks.values():
            task.cancel()
        self.tasks.clear()
        self.reset_video()

    async def send_media(self, part, reader, writer):
        # У каждого перехода своё окно. Возвращаем перегрузку именно по этой ветви.
        if part == "audio":
            first = True
            while not self.closed:
                data = await self.audio.get()
                # На длинном пути одна запись TLS на два самостоятельных
                # блока Opus экономит пакеты. Не задерживаем начало потока,
                # пустые блоки и локальные ветви. Декодер работает по 20 мс.
                if (not first and (self.distant_audio or self.rtt>=.25 or
                                   (self.flight and self.flight.tcp and self.flight.tcp[0]>=.25))
                        and len(data)>HEADER.size+80):
                    if self.audio.empty():
                        await asyncio.sleep(.022)
                    if not self.audio.empty():
                        data += self.audio.get_nowait()
                first = False
                require(not self.closed and not reader.at_eof())
                require(not self.budget or await self.budget.debit(len(data), True))
                require(not self.closed)
                writer.write(data)
                await asyncio.wait_for(writer.drain(), 2)
            return
        self.flight = flight = VideoCredit()
        flight.sample(writer,time.monotonic())
        if self.budget:
            # При подключении зрителя не заполняем его путь пачкой видео до
            # первого ответа. Затем снова работаем по фактическим подтверждениям.
            flight.warmup()
        self.video_capacity = 0
        self.credit_wait = None
        credit = asyncio.Event()
        credit.set()

        async def transmit():
            while not self.closed:
                await credit.wait()
                await self.ready.wait()
                if not self.frames or not credit.is_set():
                    continue
                if not flight.allows(len(self.frames[0])):
                    if self.video_capacity and self.credit_wait is None:
                        self.credit_wait = time.monotonic()
                    credit.clear()
                    continue
                self.credit_wait = None
                now = time.monotonic()
                flight.sample(writer,now)
                frame = HEADER.unpack_from(self.frames[0])
                delay = flight.pause(now,frame)
                if delay>.001:
                    flight.paced += 1
                    await asyncio.sleep(delay)
                    # За время ожидания могли смениться очередь и ступень.
                    continue
                record = self.frames.popleft()
                self.size -= len(record)
                if not self.frames:
                    self.ready.clear()
                if self.budget and not await self.budget.debit(len(record), True):
                    writer.close()
                    return
                if self.closed or not self.mask & (1 << HEADER.unpack_from(record)[1]):
                    continue
                sent = time.monotonic()
                flight.sent(sent,len(record))
                flight.last_frame = sent,frame[0],frame[1],frame[3]
                writer.write(record)
                await asyncio.wait_for(writer.drain(), 3)
                flight.max_drain = max(flight.max_drain,time.monotonic()-sent)

        tx = asyncio.create_task(transmit())
        acknowledgements = deque(maxlen=10)
        try:
            while not self.closed:
                data = await asyncio.wait_for(reader.readexactly(1), 12)
                require(data == b"A")
                now = time.monotonic()
                amount,delay,stalled = flight.ack(now)
                self.confirmed = now
                self.video_capacity = flight.capacity
                self.rtt = .8*self.rtt+.2*delay if self.rtt else delay
                if len(flight.arrivals)>1:
                    span = now-flight.arrivals[0][0]
                    if span>.45:
                        self.rate = sum(v for _,v,_ in list(flight.arrivals)[1:])/span
                if self.delivery:
                    self.delivery.ack(now, amount, delay)
                acknowledgements.append(now)
                if flight.congested(now, len(self.frames), stalled):
                    self.slow = now+1.1
                    if len(acknowledgements) >= 5:
                        span = acknowledgements[-1]-acknowledgements[0]
                        rate = (len(acknowledgements)-1)/max(.001, span)
                        self.cap = 4 if rate < 12 else 3 if rate < 15 else 2 if rate < 24 else 1
                credit.set()
        finally:
            tx.cancel()
            await asyncio.gather(tx, return_exceptions=True)
            self.credit_wait = None
            self.last_probe = self.next_window = self.flight = None


class PlayoutClock:
    """Общий запас для звука и видео у зрителя, по локальным монотонным часам."""
    MAX_TARGET = 1.50
    MAX_QUEUE = 1.74
    MAX_AGE = 1.80

    def __init__(self):
        self.target = .10
        self.floor = .08
        self.last = {}
        self.updated = None
        self.extended = False
        self.hold_until = 0.
        self.last_spike = None
        self.video_limit = self.MAX_TARGET

    def extend(self, now, seconds):
        self.extended = True
        self.hold_until = now+8
        self.target = max(self.target,min(seconds,self.MAX_TARGET,self.video_limit))

    def initial_delay(self, elapsed):
        # Первое назначение на уже проверенном TLS. Не учитываем время
        # поиска участника и открытия маршрута. Резерв даёт второй замер.
        if elapsed>=.40:
            self.extend(time.monotonic(), .45+.65*elapsed)

    def standby_delay(self, elapsed):
        self.floor = max(.08,min(.26,elapsed*.45))
        self.initial_delay(elapsed)
        if not self.last:
            self.target = max(self.target,self.floor)

    def profile(self, fps, bitrate):
        # Оставляем место опорному кадру и всплескам размера VP8. Обе
        # дорожки следуют меньшему пределу, даже если аудио занимает мало.
        self.video_limit = min(self.MAX_TARGET, 80/fps, .65*256*1024*8/bitrate)
        self.target = min(self.target,self.video_limit)

    def observe(self, now, excess):
        if excess<.20:
            return
        # Звук и видео часто задерживаются вместе. Один такой эпизод на
        # близком маршруте не должен добавить зрителю секунду ожидания.
        previous = self.last_spike
        if previous is None or now-previous>=.5:
            self.last_spike = now
        if self.extended or (previous is not None and .5<=now-previous<=10):
            self.extend(now, .30+1.6*excess)

    def due(self, kind, now, stamp, *, silence=False):
        previous = self.last.get(kind)
        if previous is None:
            due = now+self.target
        else:
            arrived, old, scheduled = previous
            step = (.20 if silence else .020) if kind=="audio" else (stamp-old)/1000
            elapsed = now-arrived
            if not silence and 0<step<=.5 and elapsed<=self.MAX_AGE:
                self.observe(now,elapsed-step)
            if (not 0<step<=(self.MAX_QUEUE if self.extended else .5)
                    or elapsed>(self.MAX_AGE if self.extended else 1)):
                # При обрыве или скачке временной метки не требуем
                # повторного заполнения. Сохраняем порядок уже принятых кадров.
                due = max(now, scheduled+.001)
            else:
                dt = max(0, now-self.updated)
                decay = (.025 if self.extended else .012) if now>=self.hold_until else 0.
                self.target = min(self.video_limit,max(self.floor, self.target-decay*dt,
                                  min(.34, .08+max(0,elapsed-step))))
                # Уже назначенные сроки не отодвигаем. Наращиваем запас
                # постепенно, а входящие пачки выдаём по времени захвата.
                error = now+self.target-(scheduled+step)
                drift = max(-.025*step,min(.05*step,error))
                due = max(now, scheduled+step+drift)
        self.updated = now
        self.last[kind] = now, stamp, due
        return due


class Playout:
    """Только для зрителя. Очереди существуют до выхода из текущего сеанса."""
    def __init__(self, network):
        self.net = network
        self.live = network.live
        self.clock = PlayoutClock()
        self.pending = {"audio":deque(), "video":deque()}
        self.size = {"audio":0, "video":0}
        self.peak_bytes = self.size.copy()
        self.peak_target = 0.
        self.used_extended = False
        self.work = {}
        self.player = self.reader = None
        self.path = 0
        self.delivered = {}
        self.max_wait = {"audio":0, "video":0}
        self.wait_total = {"audio":0., "video":0.}
        self.count = {"audio":0, "video":0}
        self.first = {}
        self.drops = {"audio":0, "video":0}

    def discard(self, part):
        self.pending[part].clear()
        self.size[part] = 0
        self.clock.last.pop(part,None)
        self.delivered.pop(part,None)
        self.first.pop(part,None)
        task = self.work.pop(part,None)
        if task and task is not asyncio.current_task():
            task.cancel()
        if part == "audio":
            if self.player:
                self.player.cancel()
            self.player = self.reader = None
            self.live.silent = True
        else:
            self.net.need_key = True
            if self.live.preview:
                self.live.preview.queue.clear()

    def clear(self):
        for part in self.pending:
            self.discard(part)
        self.clock = PlayoutClock()

    def read_delay(self, size, now):
        # После подъёма на HD в очереди ещё лежат кадры с более длинным
        # временем показа. Даём декодеру освободить место до чтения тела.
        # Оставляем до 48 КиБ под всплеск, но не ждём дольше 240 мс.
        if not self.clock.extended or self.size["video"]+size <= 208*1024:
            return 0.
        needed = self.size["video"]+size-208*1024
        for due,_,data,*_ in self.pending["video"]:
            needed -= len(data)
            if needed<=0:
                return min(.24,max(.001,due-now+.002))
        return 0.

    def put(self, part, data, stamp=0, track=None, key=False):
        now = time.monotonic()
        audio = part == "audio"
        if audio and self.live.muted:
            self.discard(part)
            return
        queue = self.pending[part]
        if not audio and track is not None and getattr(self.live,"profiles",None):
            self.clock.profile(*self.live.profiles[track][2:])
        due = self.clock.due(part,now,stamp,silence=audio and not data)
        self.peak_target = max(self.peak_target,self.clock.target)
        # Увеличивается только допустимое число небольших блоков.
        # Бюджет в байтах остаётся прежним при любом качестве.
        extended = self.clock.extended
        self.used_extended |= extended
        if audio:
            count, budget = (88 if extended else 28),16384
        else:
            count, budget = (96 if extended else 18),256*1024
        size = len(data)
        if len(queue)>=count or self.size[part]+size>budget:
            if audio:
                while queue and (len(queue)>=count or self.size[part]+size>budget):
                    self.size[part] -= len(queue.popleft()[2])
                    self.drops[part] += 1
            else:
                self.drops[part] += len(queue)+int(not key)
                self.discard(part)
                self.net.local.pressure = now+1.1
                if not key:
                    return
                due = self.clock.due(part,now,stamp)
        horizon = self.clock.MAX_QUEUE if extended else .54
        if due-now>horizon:
            # Пришедшая разом серия ещё помещается в память. Сдвигаем
            # начало показа вперёд и сохраняем зависимости между кадрами.
            # Для Opus оставляем штатные 20 мс на блок.
            interval = .020 if audio else min((horizon-.04)/max(1,len(queue)),
                (due-queue[0][0])/len(queue) if queue else 0.)
            for i,(old,a,d,s,t,k,p) in enumerate(queue):
                # Скачок метки при смене пути не должен отодвигать уже
                # принятые кадры за срок годности и лишать их опорного кадра.
                when = now+i*interval
                queue[i] = (when if audio else min(old,when)),a,d,s,t,k,p
            due = now+len(queue)*interval
            self.clock.last[part] = now,stamp,due
            waiting = self.work.pop(part,None)
            if waiting:
                waiting.cancel()
        if not audio and key:
            self.net.need_key = False
        queue.append((due,now,data,stamp,track,key,self.path))
        self.size[part] += size
        self.peak_bytes[part] = max(self.peak_bytes[part],self.size[part])
        if part not in self.work:
            self.work[part] = self.live.job(self.release(part))

    def feed(self, data):
        if self.player is None or self.player.done():
            self.reader = asyncio.StreamReader(limit=16384)
            self.player = self.live.job(self.live.play(self.reader))
            self.player.add_done_callback(self.player_finished)
        require(len(self.reader._buffer)+len(data)+2 <= 16384)
        self.reader.feed_data(len(data).to_bytes(2,"big")+data)

    def player_finished(self, task):
        if not task.cancelled():
            error = task.exception()
            if task is self.player and error and not isinstance(error,asyncio.TimeoutError):
                self.live.error = "Воспроизведение звука остановлено."
                self.live.close()

    async def release(self, part):
        task = asyncio.current_task()
        queue = self.pending[part]
        try:
            while queue and self.work.get(part) is task:
                delay = queue[0][0]-time.monotonic()
                if delay>0:
                    await asyncio.sleep(delay)
                    continue
                if self.net.closed or not self.net.upstream:
                    return
                due,arrival,data,stamp,track,key,path = queue.popleft()
                self.size[part] -= len(data)
                now = time.monotonic()
                if now-arrival>(self.clock.MAX_AGE if self.clock.extended else .60):
                    self.drops[part] += 1
                    if part == "video":
                        # Пропускаем только зависимый хвост. Следующий
                        # проверенный опорный кадр начинает новую цепочку.
                        while queue and not queue[0][5]:
                            self.size[part] -= len(queue.popleft()[2])
                            self.drops[part] += 1
                        if not queue:
                            self.discard(part)
                            return
                    continue
                if part == "audio":
                    if self.live.muted:
                        self.discard(part)
                        return
                    self.feed(data)
                else:
                    self.live.preview.put(track,stamp,data,key)
                    q = self.live.preview.queue
                    if q.dropped or len(q.frames)>4:
                        self.net.local.pressure = now+1.1
                        q.dropped = False
                    if q.need_key:
                        self.discard(part)
                        return
                self.max_wait[part] = max(self.max_wait[part],round((now-arrival)*1000))
                self.wait_total[part] += now-arrival
                self.count[part] += 1
                if self.delivered.get(part,(None,))[0] != path:
                    self.first[part] = path, now
                self.delivered[part] = path, now
        except Exception:
            self.live.error = "Не удалось воспроизвести трансляцию."
            self.live.close()
        finally:
            if self.work.get(part) is task:
                self.work.pop(part,None)


class Network:
    def __init__(self, live, viewer, layers, slots, view, session):
        require(type(slots) is int and slots in CAPS and type(view) is bool and (slots or view))
        self.live, self.viewer, self.layers = live, viewer, layers
        self.lobby = live.lobby
        self.me = self.lobby.me["id"]
        self.root = self.me if live.host else live.owner
        self.context = DOMAIN+(self.root+"/"+session+"/"+live.source+"/"+live.fmt).encode("ascii")
        self.slots, self.view = (ROOTS if live.host else slots), view
        require(not live.host or view)
        self.source = Source(self.context) if live.host else None
        self.rx = None
        self.members, self.outputs, self.avoid = {}, {}, {}
        self.routes, self.tokens = {}, {}
        self.twins = {}
        self.second = self.failed_second = None
        self.supports_pair = False
        # Дополнительная выдача звука требует отдельных разрешений у обеих
        # сторон. Пассивный билет и его соединения для медиа не используются.
        self.mirror_budget = Allowance(self.lobby, 2 if self.source else 0, False, optional=True)
        self.mirrors = {}
        self.mirror = None
        self.supports_mirror = False
        self.voice_lanes = {}
        self.mirror_bytes = self.mirror_wins = 0
        self.mirror_retry = 0.
        self.extra = Allowance(self.lobby, 1 if view and not self.slots else 0, view, download=True)
        self.online, self.lanes = {}, {}
        self.paired_bytes = self.parallel_bytes = self.late_bytes = 0
        self.parallel_wins = {"audio":0,"video":0}
        self.last_audio_at = None
        self.retry_audio = 0.
        self.retry_twin = 0.
        self.handoffs = 0
        self.opening_audio = {}
        self.audio_windows = {}
        self.splits = {}
        self.split_capable = False
        self.relay_probe = False
        self.merge = VideoMerge(self)
        self.pending_layer = PendingLayer()
        self.trends = {}
        self.predict = False
        self.preventive = 0
        self.upstream = None
        self.readers = {}
        self.selected = None
        self.forced = True
        self.need_key = True
        self.since = 0.
        self.demand = {0}
        self.last_voice = time.monotonic()
        self.broken = None
        self.missing = []
        self.local = viewer(0)
        self.count = self.total = 0
        self.started = time.monotonic()
        self.fps = self.kbps = 0
        self.closed = False
        self.joining = False
        self.allowance = Allowance(self.lobby, 0 if self.source else slots, view)
        self.delivery = Delivery()
        self.backup = self.failed_spare = None
        self.spares, self.tickets, self.reserved = {}, {}, {}
        self.primed, self.preparing = {}, {}
        self.losses = {}
        self.interrupted = {}
        self.switches = 0
        self.promoted_parts = set()
        self.push_capable = False
        self.early = set()
        self.fast_switches = 0
        self.alarm_capable = False
        self.urgent = asyncio.Event()
        self.alarms = 0
        self.priority_updates = 0
        self.control_link = None
        self.return_path = None
        self.guard_count = self.control_starts = self.control_losses = 0
        self.alarm_sent = None
        self.playout = Playout(self) if view and not live.host else None

    def start(self):
        if self.source:
            self.live.job(self.coordinate())
            if self.mirror_budget.window:
                self.live.job(self.sample_mirror_budget())
        else:
            self.live.job(self.follow())

    def close(self):
        self.closed = True
        self.detach()
        self.source = None
        for member in self.members.values():
            member.config = None
            if member.link:
                member.link.close()
            member.task.cancel()
        self.members.clear()

    def detach(self):
        self.return_path = None
        if self.control_link:
            self.control_link.close()
            self.control_link = None
        if self.playout:
            self.playout.clear()
        self.clear_spare()
        for reservation in self.reserved.values():
            reservation.close()
        self.reserved.clear()
        self.upstream = self.rx = self.broken = None
        self.retry_twin = self.retry_audio = 0.
        self.second = self.failed_second = None
        self.supports_pair = False
        for output in self.mirrors.values():
            output.close()
        self.mirrors.clear()
        self.mirror = None
        self.supports_mirror = False
        self.voice_lanes.clear()
        self.online.clear()
        self.last_audio_at = None
        self.lanes.clear()
        self.twins.clear()
        self.splits.clear()
        self.trends.clear()
        self.audio_windows.clear()
        self.alarm_capable = False
        self.predict = False
        self.split_capable = False
        self.relay_probe = False
        self.merge.clear()
        self.pending_layer.clear()
        self.push_capable = False
        self.missing = []
        for task in self.readers.values():
            task.cancel()
        self.readers.clear()
        for edge in self.outputs.values():
            edge.close()
        self.outputs.clear()
        self.live.connected.clear()
        self.live.silent = True
        if self.live.preview:
            self.live.preview.queue.clear()
        self.need_key = True

    def revoke(self, allowed):
        removed = set(self.members)-{i for i, _ in allowed}
        if not removed:
            return
        for who in removed:
            member = self.members.pop(who)
            member.config = None
            if member.link:
                member.link.close()
            member.task.cancel()
            if who in self.outputs:
                self.outputs.pop(who).close()
        # Отзыв действует до следующего кадра, даже если посредник ещё подключён.
        self.source.rotate()
        self.refresh()

    def publish(self, track, stamp, key, data):
        if not self.outputs:
            return
        packet = self.source.seal(track, stamp, key, data)
        if track == AUDIO:
            self.last_voice = time.monotonic()
            for who,mirror in self.mirrors.items():
                if who in self.members and self.mirror_budget.allowed():
                    if "audio" in mirror.tasks:
                        mirror.enqueue(packet, track, key)
                    # Уже выдан билет. Быстрая копия может начать с номера
                    # на несколько пакетов впереди ещё работающего посредника.
                    if self.members[who].return_ip and ("audio" in mirror.tasks or not mirror.voice_started):
                        mirror.remember_voice(self.last_voice,packet)
        self.forward(packet, track, key)

    def forward(self, packet, track, key):
        for output in self.outputs.values():
            output.enqueue(packet, track, key)

    async def sample_mirror_budget(self):
        # Опрос диска и батареи не задерживает обработку аварийного сигнала.
        while not self.closed:
            await self.mirror_budget.sample(time.monotonic())
            await asyncio.sleep(1.6)

    def assign_mirrors(self):
        # Только конечный зритель с уже занятым резервным местом у ведущего.
        # Ни дополнительного соседа, ни третьей копии при двух активных путях.
        eligible = set()
        if self.mirror_budget.allowed():
            for who,m in self.members.items():
                if (m.view and not m.maximum and m.adaptive and m.parallel and m.mirror
                        and who not in self.twins and self.spares.get(who)==self.root
                        and m.ready and m.ready==self.tickets.get(who)
                        and self.routes.get(who) in self.members):
                    eligible.add(who)
        for who in list(self.mirrors):
            if who not in eligible:
                previous = self.mirrors.pop(who)
                promoted = self.outputs.get(who)
                if (previous.tail and promoted and who in self.members and self.members[who].return_ip
                        and self.routes.get(who)==self.root and self.mirror_budget.allowed()
                        and self.members[who].ready==promoted.token):
                    promoted.tail = previous.tail
                previous.tail = None
                previous.close()
        for who in self.members:
            if len(self.mirrors)>=self.mirror_budget.maximum:
                break
            if who in eligible and who not in self.mirrors:
                self.mirrors[who] = Output(secrets.token_hex(32), 0, self.mirror_budget)

    def configure(self, children):
        require(len(children) <= self.slots)
        for who in list(self.outputs):
            if who not in children or children[who][0] != self.outputs[who].token:
                self.outputs.pop(who).close()
        for who, (token, mask) in children.items():
            require(identifier(who) and identifier(token) and integer(mask, 31) and mask)
            if who not in self.outputs:
                self.outputs[who] = Output(token, mask, None if self.source else self.allowance, self.delivery)
            else:
                edge = self.outputs[who]
                if (self.relay_probe and edge.mask==mask*2 and mask in (1,2,4,8)):
                    # К моменту смены слоя канал мог измениться. Размер окна
                    # выбирает только отправитель по текущему соединению.
                    edge.next_window = edge.helper_probe(self.live.profiles,time.monotonic())
                edge.select(mask)

    def split_plan(self, now, routes, tokens, children, selected):
        # Настройки привязаны к одноразовым билетам, а не к адресам.
        shares, current = {}, {}
        for who,(other,second) in self.twins.items():
            member = self.members[who]
            parent = routes[who]
            first = tokens[who]
            if member.stripes is None or member.paired!=second:
                continue
            left = (self.members[parent].stripes or {}).get(first)
            right = (self.members[other].stripes or {}).get(second)
            if not left or not right:
                continue
            pair = self.splits.get(who)
            if not pair or pair.tickets!=(first,second):
                pair = VideoSplit((first,second))
            current[who] = pair
            a,b = pair.choose(now,left,right)
            shares.setdefault(parent,{})[first] = a
            shares.setdefault(other,{})[second] = b
        if self.splits.keys()-current.keys():
            # Пропавшая ветвь могла не успеть доставить зависимый кадр.
            self.forced = True
        self.splits = current
        for parent,output in self.outputs.items():
            # На первом переходе тоже не повторяем кадр, если он не нужен
            # самому помощнику и ни одному из других зрителей его поддерева.
            own = selected.get(parent)
            layers = {own:FULL} if own is not None else {}
            for token,mask in children.get(parent,{}).values():
                requested = shares.get(parent,{}).get(token,FULL)
                confirmed = (self.members[parent].stripes or {}).get(token,(FULL,0))[0]
                for track in range(AUDIO):
                    if mask & (1<<track):
                        layers[track] = layers.get(track,0) | requested | confirmed
            output.layer_share = layers
        return shares

    def anticipate(self, now, routes, blocked, prepared):
        """Меняем не более одной конечной ветви за такт и только на уже готовую."""
        for who,m in self.members.items():
            if not m.warning:
                continue
            warning, m.warning = m.warning, None
            if (not m.view or m.maximum or now < m.hold_until or
                    routes.get(who)!=self.routes.get(who) or who not in self.tokens):
                continue
            parent = routes[who]
            if parent == self.root or (who,parent) in blocked:
                continue
            primary = self.tokens[who]
            other,second = self.twins.get(who,(None,None))
            if not warning <= {primary,second} or (second and m.paired!=second):
                continue
            omit = set()
            if primary in warning:
                omit.add((who,parent))
            if second in warning:
                omit.add((who,other))
            if primary not in warning:
                target = parent
            elif second and second not in warning:
                target = other
            elif who in self.spares and m.ready==self.tickets[who]:
                target = self.spares[who]
            else:
                continue
            if target != self.root and (target not in self.members or
                    not self.members[target].slots or (who,target) in blocked):
                continue
            # Изменившиеся квоты или вступление зрителя могли занять резерв.
            # Сигнал не разрешает вытеснять соседей или выбирать новый адрес.
            trial = plan(self.root,self.members,blocked|omit,self.routes,
                         {**prepared,who:target},self.twins)
            if trial != {**routes,who:target}:
                # Не больше одного дополнительного пересчёта за цикл.
                break
            for key in omit:
                self.avoid[key] = now+24
            m.hold_until = now+32
            self.preventive += 1
            return trial,blocked|omit
        return routes,blocked

    def can_raise_video(self, who, level, now):
        # Проверяем только текущую выдачу. Обратная связь от прежнего
        # билета и соседнего зрителя не разрешает повышение качества.
        parent = self.routes.get(who)
        token = self.tokens.get(who)
        if not token:
            return False
        if parent == self.root:
            output = self.outputs.get(who)
            if not output or output.token!=token or now-output.confirmed>5 or not output.rtt:
                return False
            if len(output.frames)>2 or now-output.confirmed>max(.5,output.rtt):
                return False
            output.next_window = None
            delay = 1000*output.rtt
            capacity = output.video_capacity
            member = self.members[who]
            # Не расширяем окно ретранслятора или канала без текущей
            # обратной связи. Нельзя принять отчёт зрителя за ACK.
            if (output.flight and member.hearing and member.distant and not member.maximum
                    and output.mask==1<<level and output.slow<=now
                    and output.credit_wait is None and not output.budget):
                target = self.live.profiles[level-1]
                allowance = output.flight.allowance_for(now,*target[2:])
                if allowance:
                    output.next_window = output.flight,1<<(level-1),now,*allowance
                    output.last_probe = output.flight,level,now
                    return True
                if delay>=1000:
                    return False
        else:
            helper = self.members.get(parent)
            if not helper or helper.stripes is None:
                # Клиенты без измерений сохраняют прежний регулятор.
                return True
            stats = helper.stripes.get(token)
            if not stats:
                return False
            delay = stats[1]
            if helper.probes is not None and delay>=120:
                m = self.members[who]
                return (m.hearing and not m.maximum and not m.paired and stats[0]==FULL
                        and who not in self.twins and now-helper.probed_at<1.6
                        and helper.probes.get(token)==level-1)
            # У помощника нет отдельного поля с числом байтов в пути.
            # Берём нижнюю границу его окна после замера скорости.
            capacity = (160 if delay<120 else 32)*1024
        fps,bitrate = self.live.profiles[level-1][2:]
        return VideoCredit.headroom(delay,fps,bitrate,capacity)

    def brief_ack_gap(self, who, level, now):
        edge = self.outputs.get(who)
        if not edge or not edge.last_probe or not edge.flight:
            return False
        flight, previous, at = edge.last_probe
        return (flight is edge.flight and previous==level and now-at<.85
                and now-edge.confirmed<1.1 and now>=flight.blocked_until
                and edge.credit_wait is None and not edge.frames and flight.backlog is None
                and edge.token==self.tokens.get(who) and edge.mask==1<<level)

    def refresh(self):
        # Одна смена ключа на группу одновременных входов. До неё ни один
        # новый зритель не получает ни прежнего ключа, ни разрешения на ветвь.
        if self.joining:
            self.source.rotate()
            self.joining = False
        now = time.monotonic()
        self.avoid = {k:t for k,t in self.avoid.items()
                      if k[0] in self.members and (k[1] == self.root or k[1] in self.members)
                      and t > now}
        self.interrupted = {k:t for k,t in self.interrupted.items()
                            if k[0] in self.members and k[1] in self.members and t > now}
        blocked = self.avoid.keys() | self.interrupted.keys()
        prepared = {i:p for i,p in self.spares.items() if i in self.members and
                    self.members[i].ready == self.tickets.get(i)}
        for i,(other,ticket) in self.twins.items():
            if i in self.members and self.members[i].paired==ticket:
                prepared[i] = other
        for member in self.members.values():
            member.watch_return(now)
        routes = plan(self.root, self.members, blocked, self.routes, prepared, self.twins)
        routes,blocked = self.anticipate(now,routes,blocked,prepared)
        for who,parent in routes.items():
            if parent==self.root and prepared.get(who)==self.root and self.routes.get(who)!=parent:
                self.members[who].watch_return(now,True)
        pressure = {self.root:self.since}
        ceilings = {self.root:0}
        for child, parent in routes.items():
            edge = self.outputs.get(child) if parent == self.root else None
            if parent == self.root:
                delayed, cap = (edge.slow, edge.cap) if edge else (0.,0)
            else:
                delayed, cap = self.members[parent].delayed.get(child, (0.,0))
            pressure[child] = max(delayed, pressure[parent])
            ceilings[child] = max(cap if delayed > now else 0, ceilings[parent])
            quality = self.members[child].quality.quality
            if ceilings[child] > quality.level:
                quality.level = ceilings[child]
                quality.last_change = now
        targets = {}
        for i in routes:
            m = self.members[i]
            if not m.view:
                continue
            q = m.quality.quality
            if m.start_until:
                m.warmup(now,not m.fps or
                         (i in self.spares and m.ready!=self.tickets.get(i)) or
                         (i in self.twins and m.paired!=self.twins[i][1]))
            if m.distant and self.routes.get(i) != routes[i]:
                # Прежняя оценка скорости не относится к новому пути.
                # Не меняем ступень вверх во время запроса опорного кадра.
                m.fps = m.kbps = 0
                m.cadence.clear()
                q.last_pressure = now
                m.quality.healthy = None
            cadence = m.fps
            if (m.distant and m.hearing and m.fps
                    and m.cadence and m.cadence[-1][0]==q.level):
                values = [fps for level,at,fps in m.cadence if level==q.level and now-at<6]
                if values:
                    cadence = min(1.5*m.fps,sum(values)/len(values))
            minimum = (0,18,12,10,6)[q.level]
            if m.distant and q.level and (cadence < minimum or
                    not self.can_raise_video(i,q.level,now)):
                # На длинном пути между пачками ACK удерживаем текущую
                # ступень. Не повышаем её без нового подтверждения. Реальная
                # перегрузка, отсутствие звука или смена пути отменяют запас.
                if (m.hearing and cadence>=minimum and routes[i]==self.root
                        and max(pressure[i],m.quality.pressure,m.quality.cooldown)<=now
                        and q.since is None and self.brief_ack_gap(i,q.level,now)):
                    targets[i] = max(m.quality.limit,q.level)
                    continue
                # До первых кадров и при отставании декодера не наращиваем
                # поток по одному лишь отсутствию жалобы на перегрузку.
                q.last_pressure = now
                m.quality.healthy = None
            old = m.config.get("quality") if m.config else None
            if m.distant and now < m.quality.cooldown:
                # После неудачной пробы обычный шестисекундный таймер
                # Quality.observe тоже должен дождаться окончания паузы.
                q.last_pressure = now
            targets[i] = m.quality.choose(now, pressure[i])
            if m.distant and old is not None and targets[i] > old:
                # После отката ждём устойчивого приёма на этой ступени.
                # При новой перегрузке снижение по-прежнему немедленное.
                m.quality.cooldown = max(m.quality.cooldown, now+6)
        mapping = self.layers(targets.values())
        selected = {i:mapping[v] for i,v in targets.items()}
        active_layers = self.demand
        self.demand = set(selected.values()) or {0}
        need = masks(routes, selected)
        twins = parallel_paths(self.root, self.members, routes, blocked, need, self.twins)
        tokens, children = {}, {}
        for who, parent in routes.items():
            if not need[who]:
                continue
            token = self.tokens.get(who) if parent == self.routes.get(who) else None
            if parent == self.spares.get(who):
                token = self.tickets[who]
            if who in self.twins and self.twins[who][0]==parent:
                token = self.twins[who][1]
            tokens[who] = token or secrets.token_hex(32)
            children.setdefault(parent, {})[who] = [tokens[who], need[who]]
        # Действующему второму пути уже передаётся тот же слой VP8.
        # При его повышении не создаём всплеск опорных кадров для всего зала.
        if any(level in active_layers and self.members[i].config
               and self.members[i].config.get("quality")!=level
               for i,level in selected.items()):
            # При переходе на уже работающую ступень энкодер не перезапускается.
            # Запрос объединяется с другими в общем лимите ведущего.
            self.forced = True
        if any(self.routes.get(i)!=p and not (
                self.twins.get(i)==[p,tokens[i]] and self.members[i].paired==tokens[i])
                for i,p in routes.items() if i in tokens):
            self.forced = True
        for who,(parent,ticket) in twins.items():
            children.setdefault(parent,{})[who] = [ticket,need[who]]
        self.twins = twins
        spares = alternatives(self.root, self.members, routes, blocked, tokens, self.spares, twins)
        tickets, warm = {}, {}
        for who,parent in spares.items():
            ticket = self.tickets[who] if self.spares.get(who)==parent else secrets.token_hex(32)
            tickets[who] = ticket
            warm.setdefault(parent, {})[who] = ticket
        self.spares, self.tickets = spares, tickets
        self.routes, self.tokens = routes, tokens
        self.configure(children.get(self.root, {}))
        shares = self.split_plan(now,routes,tokens,children,selected)
        self.assign_spares(warm.get(self.root, {}))
        self.assign_mirrors()
        for who,output in self.mirrors.items():
            output.distant_audio = self.members[who].distant
        issued = sum(bool(m.link and m.link.ticket) for m in self.members.values())
        for who, m in self.members.items():
            upstream = [routes[who], tokens[who]] if who in tokens else None
            config = dict(epoch=self.source.epoch, edge=upstream, children=children.get(who, {}),
                          quality=selected.get(who), key=self.source.key.hex() if m.view else None)
            if m.adaptive:
                backup = [spares[who],tickets[who]] if who in tickets else None
                config.update(backup=backup,warm=warm.get(who,{}))
                # Только конечный зритель с резервом у ведущего. Билет
                # отдельный от разрешений на медиа и живёт один вход.
                if (m.link and spares.get(who)==self.root and self.mirror_budget.allowed()
                        and not m.link.ticket and issued<ROOTS):
                    m.link.ticket = secrets.token_hex(32)
                    issued += 1
                if m.return_ip:
                    config["returnReady"] = True
                if m.link and m.link.ticket:
                    config["controlGuard"] = m.link.ticket
            if who in shares:
                config["shares"] = shares[who]
            if who in twins:
                config["parallel"] = twins[who]
            if who in self.mirrors:
                config["mirror"] = self.mirrors[who].token
            if config != m.config:
                old = m.config
                m.config = config
                if old and (old["epoch"]!=config["epoch"] or
                            (upstream and upstream==old.get("backup"))):
                    m.priority.set()
                m.change.set()

    async def coordinate(self):
        try:
            while not self.closed:
                if time.monotonic() >= self.source.next:
                    self.source.rotate()
                self.urgent.clear()
                self.refresh()
                if time.monotonic()-self.last_voice >= .20:
                    self.publish(AUDIO, 0, False, b"")
                try:
                    await asyncio.wait_for(self.urgent.wait(),.2)
                except asyncio.TimeoutError:
                    pass
                else:
                    # Несколько одновременных отказов требуют одного пересчёта.
                    await asyncio.sleep(.01)
        except Exception:
            self.live.error = "Раздача остановлена. Запустите трансляцию заново."
            self.live.close()

    async def send_control(self, writer, value):
        if isinstance(writer,ControlLink):
            await writer.send(value)
        else:
            await self.live.send(writer,value)

    async def priority_reply(self, who, member, reader, writer):
        # TLS сохраняет порядок. До ответа на предыдущий опрос разрешаем
        # ровно одно внеочередное назначение по тому же соединению.
        incoming = asyncio.create_task(message(reader))
        urgent = asyncio.create_task(member.priority.wait())
        ahead = None
        try:
            await asyncio.wait((incoming,urgent),return_when=asyncio.FIRST_COMPLETED)
            if not incoming.done() and member.priority.is_set():
                require(not self.closed and self.members.get(who) is member and
                        any(uid==who for uid,_ in self.live.allowed))
                config = member.config
                require(config and config["epoch"]==self.source.epoch and
                        (member.view or config["key"] is None))
                member.change.clear()
                member.priority.clear()
                ahead = config,time.monotonic()
                await asyncio.wait_for(self.send_control(writer,assignment(config)),3)
                self.priority_updates += 1
            return await incoming,ahead
        finally:
            urgent.cancel()
            incoming.cancel()
            await asyncio.gather(urgent,incoming,return_exceptions=True)

    async def control(self, who, info, reader, writer, task):
        require(self.source and any(uid == who for uid,_ in self.live.allowed)
                and who not in self.members and len(self.members) < AUDIENCE)
        slots, view, limit = info["slots"], info["view"], info["limit"]
        adaptive = "offer" in info
        require(set(info)-{"offer"} == {"live","dist","part","source","format","slots","view","limit"}
                and type(view) is bool and type(slots) is int and slots in CAPS
                and (view or slots) and integer(limit, 4))
        member = Member(slots, view, limit, task, self.viewer)
        member.adaptive = adaptive
        if adaptive:
            self.consider(who,member,info["offer"],True)
        else:
            require(view)
            member.slots = 0
        self.members[who] = member
        if adaptive and view and not slots and self.mirror_budget.window:
            def current():
                return (not self.closed and self.members.get(who) is member
                        and any(i==who for i,_ in self.live.allowed) and self.lobby.route_current())
            reader = writer = member.link = ControlLink(reader,writer,self.live.send,self.mirror_budget,current)
        self.lobby.guests.discard(task)
        self.live.tasks.add(task)
        previous = None
        try:
            self.joining |= view
            member.change.clear()
            await asyncio.wait_for(member.change.wait(), 3)
            while self.members.get(who) is member:
                config = member.config
                member.change.clear()
                member.priority.clear()
                update = {} if config == previous else assignment(config)
                if previous is None:
                    update.update(public=self.source.public, floor=list(self.source.numbers), pushReserve=True, pairCapable=True, splitVideo=1, relayProbe=1, predictRoute=1, reserveAlarm=1, mirrorAudio=1, returnCapable=bool(member.link))
                first = previous is None
                sent = time.monotonic()
                await asyncio.wait_for(self.send_control(writer, update), 3)
                previous = config
                reply,ahead = await self.priority_reply(who,member,reader,writer)
                if first and view and time.monotonic()-sent > .20:
                    # Оставляем место звуку при первом заполнении длинного пути.
                    # Обычный регулятор дальше пробует вернуть исходное качество.
                    member.distant = True
                    q = member.quality.quality
                    q.last_change = time.monotonic()
                    member.start_until = q.last_change+20
                    member.warmup(q.last_change,True)
                if self.members.get(who) is not member:
                    return
                self.feedback(who, member, reply)
                if ahead:
                    previous,at = ahead
                    # Оба ответа обязательны и проверяются по порядку.
                    # Ожидание первого не продлевает срок второго.
                    left = 6-(time.monotonic()-at)
                    require(left>0)
                    reply = await asyncio.wait_for(message(reader),left)
                    if self.members.get(who) is not member:
                        return
                    self.feedback(who,member,reply)
                # Между запросами ответов не ожидаем. Уход посредника
                # обнаруживаем по закрытию TLS, не ждём следующего опроса.
                eof = asyncio.create_task(member.link.changed.wait() if member.link else reader.read(1))
                changed = asyncio.create_task(member.change.wait())
                try:
                    done, _ = await asyncio.wait((eof, changed), timeout=.85,
                                                 return_when=asyncio.FIRST_COMPLETED)
                    if eof in done:
                        return
                finally:
                    eof.cancel()
                    changed.cancel()
                    await asyncio.gather(eof, changed, return_exceptions=True)
                if done and not member.priority.is_set():
                    await asyncio.sleep(.04)
        finally:
            if member.link:
                member.link.close()
            if self.members.get(who) is member:
                del self.members[who]
                self.losses[who] = time.monotonic()+40
                if not self.closed:
                    if view:
                        self.source.rotate()
                    self.refresh()
            self.live.tasks.discard(task)

    def consider(self, who, member, offer, initial=False):
        require(isinstance(offer,list) and len(offer)==2 and integer(offer[0],member.maximum)
                and integer(offer[1],3))
        slots, grade = offer
        now = time.monotonic()
        if self.losses.get(who,0) > now:
            grade = max(0,grade-2)
        if not slots and member.slots and not initial:
            # Приостановка по местным правилам может опередить сообщение
            # о ней. Для возобновления хватит обычного интервала в 8 секунд.
            self.interrupted = {k:t for k,t in self.interrupted.items() if k[1] != who}
        if initial or grade < member.grade or slots < member.slots:
            member.grade, member.slots = grade, slots
            member.better = now+8
        elif now >= member.better and (grade,slots) != (member.grade,member.slots):
            member.grade, member.slots = grade, slots
            member.better = now+8

    def accepts_return(self, who, address):
        member = self.members.get(who)
        return bool(self.source and not self.closed and member and member.link and not member.link.closed and member.link.current()
                    and member.view and not member.maximum and member.return_ip==address)

    def bind_return(self, who, member, address):
        require(member.link and not member.link.closed and member.link.current() and member.view and not member.maximum
                and member.return_ip is None and isinstance(address,str) and "%" not in address)
        ip = ipaddress.IPv6Address(address)
        require(ip in ipaddress.IPv6Network("200::/8") and str(ip)==address
                and address!=self.lobby.me["address"]
                and all(address!=p["address"] for p,_ in self.lobby.known.values())
                and all(address!=m.return_ip for m in self.members.values()))
        member.return_ip = address
        member.link.split_route = True
        self.urgent.set()

    async def reserve_stream(self, parent):
        contact = self.lobby.known[parent]
        if parent==self.root and self.return_path and self.extra.allowed():
            return await self.lobby.signal_stream(*contact,reserve=self.return_path)
        return await self.lobby.signal_stream(*contact)

    def feedback(self, who, member, reply):
        if member.adaptive:
            self.consider(who, member, reply.pop("offer",None))
            if "returnIP" in reply:
                self.bind_return(who,member,reply.pop("returnIP"))
            ready, failed = reply.pop("ready",False),reply.pop("failed",False)
            require((ready is None or identifier(ready)) and (failed is None or identifier(failed)))
            stripes = reply.pop("stripes",None)
            if stripes is not None:
                require(isinstance(stripes,dict) and len(stripes)<=member.maximum
                        and all(identifier(k) and isinstance(v,list) and len(v)==2
                                and integer(v[0],FULL) and v[0] and integer(v[1],5000) and v[1]
                                for k,v in stripes.items()))
            probes = reply.pop("probes",None)
            if probes is not None:
                require(isinstance(probes,dict) and stripes is not None
                        and len(probes)<=member.maximum
                        and all(k in stripes and stripes[k][0]==FULL and integer(v,3)
                                for k,v in probes.items()))
                # Запоздавшие ответы на предыдущий билет не дают полномочий.
                current = {token:mask for token,mask in member.config["children"].values()}
                member.probed_at = time.monotonic()
                probes = {k:v for k,v in probes.items() if current.get(k)==2<<v}
            member.probes = probes
            member.stripes = stripes
            warning = reply.pop("rising",[])
            require(isinstance(warning,list) and len(warning)<=2
                    and all(identifier(t) for t in warning) and len(set(warning))==len(warning)
                    and (not warning or (member.view and not member.maximum)))
            member.warning = set(warning) if warning else None
            mirror = reply.pop("mirror", False)
            require(type(mirror) is bool and (not mirror or (member.view and not member.maximum)))
            member.mirror = mirror
            pair = reply.pop("pair", None)
            if pair is not None:
                require(isinstance(pair,list) and len(pair)==3 and type(pair[0]) is bool
                        and all(x is None or identifier(x) for x in pair[1:])
                        and not member.maximum and member.view)
                enabled, active, lost = pair
                member.parallel = enabled
                member.paired = None
                if who in self.twins:
                    parent, ticket = self.twins[who]
                    if lost == ticket:
                        self.avoid[who,parent] = time.monotonic()+40
                    elif enabled and active == ticket:
                        member.paired = ticket
            member.ready = ready if ready == self.tickets.get(who) else None
            now = time.monotonic()
            unavailable = failed is not None and failed==self.tickets.get(who)
            retry = member.reserve_delay(now,unavailable)
            if unavailable:
                self.avoid[who,self.spares[who]] = now+retry
        require(set(reply) == {"limit","busy","broken","missing","fps","kbps","audio","need","slow"}
                and integer(reply["limit"],4) and integer(reply["fps"],120) and integer(reply["kbps"],50000)
                and all(type(reply[k]) is bool for k in ("busy","audio","need")))
        member.fps, member.kbps, member.hearing = reply["fps"], reply["kbps"], reply["audio"]
        q = member.quality
        q.limit = reply["limit"]
        now = time.monotonic()
        if reply["busy"] or not member.hearing or not member.fps:
            member.cadence.clear()
        elif member.distant:
            member.cadence.append((q.quality.level,now,member.fps))
        if reply["busy"]:
            q.pressure = now+1.05
        q.acknowledge(now, not reply["busy"])
        slow, missing = reply["slow"], reply["missing"]
        require(isinstance(missing, list) and len(missing) <= member.maximum and all(identifier(s) for s in missing))
        require(isinstance(slow, dict) and len(slow) <= member.maximum
                and all(identifier(s) and integer(v,4) for s,v in slow.items()))
        assigned = member.config["children"]
        member.delayed = {i:(now+1.1,slow[token]) for i,(token,_) in assigned.items() if token in slow}
        for child,token in member.config.get("warm",{}).items():
            if token in missing:
                self.avoid[child, who] = now+60
        for child,(token,_) in assigned.items():
            if token in missing:
                self.avoid[child, who] = now+60
        self.forced |= reply["need"]
        bad = reply["broken"]
        if bad is not None:
            require(identifier(bad))
            if bad == self.tokens.get(who) and self.routes[who] != self.root:
                # Отказ выдачи может прийти до сообщения об исчерпании
                # бюджета. Дадим узлу восстановиться, при повторе отступим дольше.
                parent = self.routes[who]
                if self.members[parent].slots:
                    repeated = self.losses.get(parent,0)>now
                    self.interrupted[who, parent] = now+(40 if repeated else 6)
                    self.losses[parent] = now+40

    def clear_spare(self):
        for task in self.preparing.values():
            task.cancel()
        self.preparing.clear()
        for reader, writer in self.primed.values():
            writer.close()
        self.primed.clear()
        self.early.clear()
        self.backup = self.failed_spare = None
        self.alarm_sent = None
        if self.playout:
            self.playout.clock.standby_delay(0.)

    def standby(self, edge):
        if edge != self.backup:
            self.clear_spare()
            self.backup = edge
        if not edge or self.closed:
            return
        parent, token = edge
        if parent not in self.lobby.known:
            self.failed_spare = token
            return
        for part in ("audio","video"):
            pair = self.primed.get(part)
            if pair and pair[0].at_eof():
                self.primed.pop(part)[1].close()
                self.failed_spare = token
            if part not in self.preparing and part not in self.primed and not self.failed_spare:
                self.preparing[part] = self.live.job(self.prepare(part, parent, token))

    async def prepare(self, part, parent, token):
        task = asyncio.current_task()
        for attempt in range(3):
            writer = None
            try:
                reader, writer = await self.reserve_stream(parent)
                if self.closed or self.preparing.get(part) is not task:
                    return
                push = self.push_capable and parent == self.root and self.view
                prefix = "listen-" if push else "ready-"
                sent = time.monotonic()
                await self.live.send(writer, self.hello(prefix+part, ticket=token))
                require(await asyncio.wait_for(reader.readexactly(1),5)==b"R")
                if self.closed or self.preparing.get(part) is not task:
                    return
                if push and part=="audio" and self.playout:
                    self.playout.clock.standby_delay(time.monotonic()-sent)
                self.primed[part] = reader, writer
                writer = None
                if push:
                    self.early.add(part)
                    return await self.monitor_push(part, token)
                return await self.monitor_spare(part, token)
            except Exception:
                if self.closed or self.preparing.get(part) is not task:
                    return
                if writer:
                    writer.close()
                    writer = None
                if attempt==2:
                    self.failed_spare = token
                else:
                    # Другую уже подтверждённую половину не трогаем.
                    await asyncio.sleep(.45*(1 << attempt))
            finally:
                if writer:
                    writer.close()

    async def monitor_push(self, part, token):
        # Единственный читатель до назначения ветви. Данные не передаём
        # декодеру до подтверждения по управляющему каналу.
        reader, writer = self.primed[part]
        try:
            last = 0.
            while not self.closed:
                signal = await asyncio.wait_for(reader.readexactly(1),12)
                if signal == b"A":
                    return True
                now = time.monotonic()
                require(signal == b"K" and now-last>=1)
                last = now
        except (OSError, EOFError, ValueError, asyncio.TimeoutError):
            if self.preparing.get(part) is asyncio.current_task():
                self.failed_spare = token
                self.primed.pop(part,None)
                self.early.discard(part)
            writer.close()
        return False

    async def monitor_spare(self, part, token):
        task = asyncio.current_task()
        reader, writer = self.primed[part]
        try:
            while self.preparing.get(part) is task and not self.failed_spare:
                await asyncio.sleep(RESERVE_INTERVAL)
                if self.preparing.get(part) is not task:
                    return
                writer.write(b"K")
                require(await asyncio.wait_for(reader.readexactly(1),3) == b"K")
        except (OSError, EOFError, ValueError, asyncio.TimeoutError):
            if self.preparing.get(part) is task:
                self.failed_spare = token
                self.primed.pop(part, None)
                writer.close()

    def assign_spares(self, rows):
        for who,reserve in list(self.reserved.items()):
            if rows.get(who) == reserve.token:
                continue
            self.reserved.pop(who)
            edge = self.outputs.get(who)
            if edge and edge.token == reserve.token:
                reserve.promoted.set()
            else:
                reserve.close()
        for who,token in rows.items():
            if who not in self.reserved:
                self.reserved[who] = Reservation(token)

    def notify_loss(self, token):
        # Только уже открытый канал к ведущему. Медиа по-прежнему требуют
        # назначения с управляющего соединения и проверки подписи источника.
        if (not self.alarm_capable or self.closed or not self.view or self.second
                or not self.upstream or self.upstream[1]!=token or not self.backup
                or self.backup[0]!=self.root or self.failed_spare
                or self.early!={"audio","video"} or len(self.primed)!=2
                or self.alarm_sent==self.backup[1]):
            return
        self.alarm_sent = self.backup[1]
        try:
            self.primed["audio"][1].write(b"F"+bytes.fromhex(token))
        except (OSError, RuntimeError):
            return
        self.failure(token)

    def signal_loss(self, who, spare, token):
        m = self.members.get(who)
        if (self.closed or not self.source or not m or not m.view or not m.adaptive
                or self.reserved.get(who) is not spare or self.spares.get(who)!=self.root
                or self.tickets.get(who)!=spare.token or set(spare.tasks)!={"audio","video"}
                or who in self.twins or self.tokens.get(who)!=token
                or not self.lobby.route_current()):
            return False
        parent = self.routes.get(who)
        if parent not in self.members or (who,parent) in self.interrupted:
            return False
        # Один отказ относится только к данной выдаче. Не меняем оценку
        # других зрителей и не разрешаем клиенту назначить себе родителя.
        self.interrupted[who,parent] = time.monotonic()+6
        m.ready = spare.token
        self.alarms += 1
        self.urgent.set()
        return True

    async def await_alarm(self, who, spare, reader):
        try:
            if await reader.readexactly(1)==b"F":
                value = await asyncio.wait_for(reader.readexactly(32),2)
                self.signal_loss(who,spare,value.hex())
        except (EOFError, OSError, asyncio.TimeoutError):
            pass

    async def accept_spare(self, who, part, ticket, reader, writer, task, push=False):
        spare = self.reserved.get(who)
        if push:
            require(self.source and who in self.members and self.members[who].view and
                    self.members[who].adaptive)
        require(spare and part not in spare.tasks and secrets.compare_digest(ticket, spare.token))
        require(self.source or self.allowance.allowed())
        self.lobby.guests.discard(task)
        self.live.tasks.add(task)
        spare.tasks[part] = task
        alarm = None
        try:
            writer.write(b"R")
            await asyncio.wait_for(writer.drain(), 2)
            if push:
                if part=="audio":
                    alarm = asyncio.create_task(self.await_alarm(who,spare,reader))
                while not self.closed:
                    try:
                        await asyncio.wait_for(spare.promoted.wait(),RESERVE_INTERVAL)
                    except asyncio.TimeoutError:
                        require(not reader.at_eof() and self.reserved.get(who) is spare)
                        writer.write(b"K")
                        await asyncio.wait_for(writer.drain(),2)
                    else:
                        require(self.source and who in self.members and self.members[who].view
                                and self.lobby.route_current() and not reader.at_eof())
                        return
                raise ValueError()
            last = 0.
            while not self.closed:
                signal = await asyncio.wait_for(reader.readexactly(1),20)
                if signal == b"P":
                    await asyncio.wait_for(spare.promoted.wait(),3)
                    return
                now = time.monotonic()
                require(signal == b"K" and now-last >= 1 and
                        (self.reserved.get(who) is spare or spare.promoted.is_set()))
                last = now
                writer.write(b"K")
                await asyncio.wait_for(writer.drain(), 2)
            raise ValueError()
        finally:
            spare.tasks.pop(part,None)
            self.live.tasks.discard(task)
            if alarm:
                alarm.cancel()
                await asyncio.gather(alarm,return_exceptions=True)

    async def serve(self, sender, info, reader, writer):
        who, part = sender["id"], info["part"]
        require(not self.closed and self.live.active == info["live"] and self.lobby.route_current()
                and type(info["dist"]) is int and info["dist"] == 1 and info["source"] == self.live.source and info["format"] == self.live.fmt)
        task = asyncio.current_task()
        if part == "control":
            await self.control(who, info, reader, writer, task)
            return
        require(set(info) == {"dist","live","part","ticket","source","format"} and identifier(info["ticket"]))
        if part=="guard":
            member = self.members.get(who)
            link = member.link if member else None
            require(self.source and link and link.ticket and link.current() and not link.used
                    and self.mirror_budget.allowed() and member.view and not member.maximum
                    and (self.spares.get(who)==self.root or self.routes.get(who)==self.root)
                    and secrets.compare_digest(link.ticket,info["ticket"]))
            writer.write(b"G")
            self.lobby.guests.discard(task)
            await link.add(True,reader,writer)
            return
        if part in ("ready-audio","ready-video","listen-audio","listen-video"):
            mode,part = part.split("-")
            await self.accept_spare(who, part, info["ticket"], reader, writer, task, mode=="listen")
        edge = self.outputs.get(who)
        mirror = self.mirrors.get(who)
        if mirror and secrets.compare_digest(info["ticket"],mirror.token):
            require(self.source and part=="audio" and self.mirror_budget.allowed()
                    and who in self.members and self.members[who].view and who not in self.twins
                    and self.spares.get(who)==self.root and who in self.reserved
                    and self.members[who].ready==self.reserved[who].token)
            edge = mirror
        require((self.source or self.allowance.allowed()) and not self.closed)
        require(edge and part in ("audio","video") and part not in edge.tasks
                and set(info) == {"dist","live","part","ticket","source","format"}
                and identifier(info["ticket"]) and secrets.compare_digest(info["ticket"],edge.token))
        self.lobby.guests.discard(task)
        self.live.tasks.add(task)
        edge.tasks[part] = task
        try:
            if part == "video":
                if not edge.begin_video(self.source.epoch if self.source else self.rx.epoch):
                    self.forced = True
            else:
                while not edge.audio.empty():
                    edge.audio.get_nowait()
            writer.write(b"A")
            if part=="audio" and self.source and not edge.voice_started:
                # Один хвост на первом подключении по билету. При возврате
                # на тот же билет порядковый номер уже мог продвинуться.
                edge.voice_started = True
                owner = self.mirrors if edge is mirror else self.outputs
                epoch = self.source.epoch
                history = edge.last_voice(time.monotonic(),epoch)
                if edge is not mirror:
                    edge.tail = None
                if (history and self.mirror_budget.allowed()
                        and await self.mirror_budget.debit(len(history),True)):
                    require(not self.closed and owner.get(who) is edge and not edge.closed)
                    if (self.source.epoch==epoch and self.mirror_budget.allowed()
                            and who in self.members and self.members[who].view):
                        writer.write(history)
            await edge.send_media(part, reader, writer)
        finally:
            if not edge.closed and not self.closed and edge is not mirror:
                self.delivery.failures.append(time.monotonic())
            edge.tasks.pop(part, None)
            self.live.tasks.discard(task)

    def hello(self, part, **extra):
        return dict(live=self.live.active, dist=1, part=part, source=self.live.source,
                    format=self.live.fmt, **extra)

    def risk(self, now):
        if not (self.predict and self.view and not self.slots and self.upstream and
                self.upstream[0]!=self.root and not self.broken):
            return []
        if self.second:
            if not self.pair_ready():
                return []
            for _,token in (self.upstream,self.second):
                if token not in self.trends or not self.trends[token].receiving(now):
                    return []
        elif not (self.backup and len(self.primed)==2 and not self.failed_spare):
            return []
        return [edge[1] for edge in (self.upstream,self.second) if edge
                and edge[1] in self.trends
                and all((edge[1],p) in self.online for p in ("audio","video"))
                and self.trends[edge[1]].warning(now)]

    def offer(self):
        slots = self.allowance.slots
        grade = min(self.allowance.grade,self.delivery.score(time.monotonic()))
        if grade == 0:
            slots = min(1,slots)
        return [slots,grade]

    async def protect_control(self, link, ticket):
        writer = None
        try:
            # Повтор допустим только до первой передачи разового билета.
            for delay in (0.,1.,3.):
                if delay:
                    await asyncio.sleep(delay)
                if link.closed or not link.current() or not self.extra.allowed():
                    return
                try:
                    reader,writer = await self.reserve_stream(self.root)
                    break
                except (OSError, EOFError, asyncio.TimeoutError):
                    if delay==3.:
                        return
            if not link.current() or link.closed or not self.extra.allowed():
                return
            await self.live.send(writer,self.hello("guard",ticket=ticket))
            require(await asyncio.wait_for(reader.readexactly(1),5)==b"G")
            if link.current() and not link.closed and self.extra.allowed():
                link.add(True,reader,writer)
                self.guard_count += 1
                writer = None
        except (OSError, EOFError, ValueError, asyncio.TimeoutError):
            pass
        finally:
            if writer:
                writer.close()

    async def follow(self):
        delay = .5
        while not self.closed:
            writer = None
            try:
                await self.allowance.sample(time.monotonic())
                reader, writer = await self.lobby.signal_stream(*self.lobby.known[self.root])
                requested = time.monotonic()
                self.control_starts += 1
                await self.live.send(writer, self.hello("control", slots=self.slots, offer=self.offer(),
                                                         view=self.view, limit=self.live.limit))
                offered = None
                link = None
                if self.view and not self.slots and self.extra.window:
                    def current():
                        return not self.closed and self.control_link is link and self.lobby.route_current()
                    reader = link = self.control_link = ControlLink(reader,writer,self.live.send,self.extra,current)
                while not self.closed:
                    update = await message(reader)
                    elapsed = time.monotonic()-requested
                    if self.closed:
                        return
                    await self.allowance.sample(time.monotonic())
                    if self.closed:
                        return
                    if self.extra.maximum and (self.supports_pair or update.get("pairCapable") is True):
                        await self.extra.sample(time.monotonic())
                        if self.closed:
                            return
                    if update:
                        first = self.rx is None
                        if first and link and self.extra.allowed() and update.get("returnCapable") is True:
                            offered = getattr(self.lobby,"air_reserve",None)
                        if update.get("returnReady") is True:
                            require(offered)
                            require(link)
                            self.return_path = offered
                            link.split_route = True
                        if offered and not self.return_path:
                            # Выдача по первому адресу начинается сразу. Ждём
                            # подтверждения привязки лишь для резерва у ведущего.
                            update = dict(update,backup=None)
                            update.pop("mirror",None)
                            update.pop("controlGuard",None)
                        self.apply(update)
                        if first and self.playout:
                            self.playout.clock.initial_delay(elapsed)
                    if link:
                        ticket = update.get("controlGuard")
                        if (ticket and link.connecting is None and self.extra.allowed()
                                and self.backup and self.backup[0]==self.root):
                            require(identifier(ticket))
                            link.connecting = asyncio.create_task(self.protect_control(link,ticket))
                        if link.dual() and not self.extra.allowed():
                            link.drop(True)
                    if self.mirror and (not self.extra.allowed() or self.live.muted):
                        self.listen_mirror(None)
                    if self.second and not self.extra.allowed():
                        self.listen(self.upstream, None, {})
                    available = self.offer()[0]
                    if len(self.outputs)+len(self.reserved)>available:
                        self.assign_spares({})
                        while len(self.outputs)>available:
                            self.outputs.popitem()[1].close()
                    require(self.rx)
                    delay = .5
                    now = time.monotonic()
                    busy = self.live.busy or self.local.pressure > now
                    need = self.need_key and self.view and self.upstream or any(
                        e.wait_key & e.mask and "video" in e.tasks for e in self.outputs.values())
                    features = {}
                    if update and first and offered:
                        features["returnIP"] = offered[1]
                    warning = self.risk(now)
                    if warning and not busy:
                        features["rising"] = warning
                    if self.split_capable:
                        features["stripes"] = {e.token:[e.share,e.cost(now)] for e in self.outputs.values()
                                               if "video" in e.tasks and e.confirmed}
                        if self.relay_probe and self.slots:
                            features["probes"] = {
                                e.token:probe[1].bit_length()-1 for e in self.outputs.values()
                                if (probe:=e.helper_probe(self.live.profiles,now))}
                    if self.supports_pair and self.extra.maximum:
                        active = self.second[1] if self.pair_ready() else None
                        features["pair"] = [self.extra.allowed(), active, self.failed_second]
                        if self.supports_mirror:
                            features["mirror"] = bool(self.extra.allowed() and not self.live.muted
                                                      and now>=self.mirror_retry)
                    await asyncio.wait_for(self.send_control(link or writer, dict(**features,
                        limit=self.live.limit, busy=busy, broken=self.broken,
                        fps=self.fps if now-self.started < 2 else 0,
                        kbps=self.kbps if now-self.started < 2 else 0, missing=self.missing, need=bool(need),
                        offer=self.offer(), failed=self.failed_spare,
                        ready=self.backup[1] if len(self.primed)==2 and not self.failed_spare else None,
                        slow={e.token:e.cap for e in self.outputs.values() if e.slow > now},
                        audio=not self.live.silent and "audio" in self.live.connected)), 3)
            except Exception:
                if not self.closed:
                    self.control_losses += 1
            finally:
                if self.control_link:
                    self.control_link.close()
                    self.control_link = None
                if not self.closed:
                    self.detach()
                if writer:
                    writer.close()
            if self.closed:
                return
            await asyncio.sleep(delay)
            delay = min(5, delay*2)

    def resolve(self, label, token):
        require(identifier(label) and identifier(token))
        return next((uid for uid in self.lobby.known if reference(token, uid) == label), None)

    def apply(self, update):
        if not self.rx:
            floor = update["floor"]
            require(identifier(update["public"]) and isinstance(floor, list) and len(floor)==6
                    and all(integer(n,2**64-1) for n in floor))
            self.rx = Receiver(self.context, update["public"], floor)
            self.push_capable = update.get("pushReserve") is True
            self.supports_pair = update.get("pairCapable") is True
            self.split_capable = update.get("splitVideo")==1
            self.relay_probe = self.split_capable and update.get("relayProbe")==1
            self.predict = update.get("predictRoute")==1
            self.alarm_capable = update.get("reserveAlarm")==1
            self.supports_mirror = update.get("mirrorAudio")==1
        epoch, key = update["epoch"], update["key"]
        require(integer(epoch, 0xffffffff) and epoch >= self.rx.epoch and epoch > 0
                and (identifier(key) if self.view else key is None))
        if epoch > self.rx.epoch:
            self.merge.clear()
            self.trends.clear()
            self.pending_layer.clear()
            self.rx.install(epoch, key)
        edge, children, level = update["edge"], update["children"], update["quality"]
        require(isinstance(children, dict) and len(children) <= self.slots
                and (level is None or self.view and integer(level,4)))
        resolved, self.missing = {}, []
        for label, item in children.items():
            require(isinstance(item, list) and len(item)==2)
            who = self.resolve(label, item[0])
            if not who:
                self.missing.append(item[0])
                continue
            require(who not in (self.me, self.root) and who not in resolved)
            resolved[who] = item
        if edge is not None:
            require(isinstance(edge,list) and len(edge)==2)
            parent = self.resolve(*edge)
            require(parent != self.me and parent not in resolved)
            edge = [parent, edge[1]]
        else:
            require(not children and level is None)
        warm = update.get("warm", {})
        require(isinstance(warm,dict) and len(children)+len(warm)<=self.slots)
        tickets = {}
        for label,ticket in warm.items():
            who = self.resolve(label,ticket)
            if not who:
                self.missing.append(ticket)
                continue
            require(who not in (self.me,self.root) and who not in resolved and who not in tickets
                    and (not edge or who!=edge[0]))
            tickets[who] = ticket
        reserve = update.get("backup")
        if reserve is not None:
            require(edge and isinstance(reserve,list) and len(reserve)==2)
            parent = self.resolve(*reserve)
            require(not parent or (parent not in (self.me,edge[0]) and parent not in resolved and parent not in tickets))
            reserve = [parent,reserve[1]]
        second = update.get("parallel")
        if second is not None:
            require(self.supports_pair and self.extra.maximum and edge and edge[0]!=self.root
                    and level is not None and isinstance(second,list) and len(second)==2
                    and second[1]!=edge[1] and (not reserve or second[1]!=reserve[1]))
            other = self.resolve(*second)
            require(not other or (other not in (self.me,self.root,edge[0]) and
                    (not reserve or other!=reserve[0])))
            second = [other,second[1]] if self.extra.allowed() else None
        mirror = update.get("mirror")
        if mirror is not None:
            require(self.supports_mirror and self.extra.maximum and self.view and identifier(mirror)
                    and edge and edge[0] and edge[0] != self.root and reserve and reserve[0] == self.root
                    and mirror not in (edge[1],reserve[1]) and not update.get("parallel"))
            if not self.extra.allowed() or self.live.muted:
                mirror = None
        available = self.offer()[0]
        if len(resolved)+len(tickets)>available:
            tickets = {}
            resolved = dict(list(resolved.items())[:available])
        shares = update.get("shares",{})
        require(isinstance(shares,dict) and (not shares or self.split_capable)
                and len(shares)<=len(children)
                and all(identifier(k) and integer(v,FULL) and v
                        and any(row[0]==k for row in children.values()) for k,v in shares.items()))
        self.configure(resolved)
        for output in self.outputs.values():
            output.share = shares.get(output.token,FULL)
        self.assign_spares(tickets)
        warm_pair = {}
        if edge and edge == self.backup and len(self.primed)==2 and not self.failed_spare:
            for part,pair in self.primed.items():
                pushed = part in self.early
                monitor = self.preparing.pop(part) if pushed else self.preparing[part]
                warm_pair[part] = pair,monitor,pushed
            self.primed = {}
        self.standby(reserve)
        changed = level != self.selected
        if self.playout and level is not None and getattr(self.live,"profiles",None):
            self.playout.clock.profile(*self.live.profiles[level][2:])
        if changed:
            self.merge.clear()
            self.need_key = True
            self.selected = level
            for trend in self.trends.values():
                trend.video = TransitTrend()
        if self.mirror and (edge!=self.upstream or mirror!=self.mirror):
            self.listen_mirror(None)
        self.listen(edge, second, warm_pair)
        self.listen_mirror(mirror)
        if changed:
            now = time.monotonic()
            for record,fields,last in self.pending_layer.take(edge,epoch,level,now):
                self.present(record,fields,last,now)

    def listen_mirror(self, token):
        if self.mirror == token:
            return
        if self.mirror:
            slot = self.mirror,"audio"
            task = self.readers.pop(slot,None)
            if task:
                task.cancel()
            self.audio_windows.pop(self.mirror,None)
            self.voice_lanes.pop(self.mirror,None)
        self.mirror = token
        if token:
            self.readers[token,"audio"] = self.live.job(self.read_mirror(token))

    async def read_mirror(self, token):
        # Это отдельный разрешённый поток. Его обрыв не считается потерей
        # основного пути и не может пометить готовыми резервные соединения.
        for delay in (0.,1.,3.):
            if delay:
                await asyncio.sleep(delay)
            if self.closed or self.mirror!=token or not self.extra.allowed():
                return
            writer = None
            try:
                reader, writer = await self.reserve_stream(self.root)
                if self.closed or self.mirror!=token or not self.extra.allowed():
                    return
                await self.live.send(writer, self.hello("audio",ticket=token))
                require(await asyncio.wait_for(reader.readexactly(1),5)==b"A")
                if self.closed or self.mirror!=token:
                    return
                await self.receive("audio",reader,writer)
                return
            except Exception:
                if self.closed or self.mirror!=token:
                    return
            finally:
                if writer:
                    writer.close()
        if not self.closed and self.mirror==token:
            self.mirror_retry = time.monotonic()+8

    def pair_ready(self):
        return bool(self.second and not self.failed_second and
                    all((self.second[1],p) in self.online for p in ("audio","video")))

    def listen(self, edge, second, warm_pair):
        if edge==self.upstream and second==self.second:
            return
        self.pending_layer.clear()
        keep = {e[1]:e[0] for e in (edge,second) if e}
        for token in self.voice_lanes.keys()-keep.keys():
            del self.voice_lanes[token]
        for token in self.audio_windows.keys()-keep.keys():
            del self.audio_windows[token]
        for token in self.trends.keys()-keep.keys():
            del self.trends[token]
        for old in (self.upstream,self.second):
            if old and old[1] in keep:
                require(keep[old[1]]==old[0])
        for slot in list(self.readers):
            if slot[0] not in keep:
                self.readers.pop(slot).cancel()
                self.online.pop(slot,None)
                self.lanes.pop(slot[0],None)
        self.live.connected.intersection_update({part for _,part in self.online})
        if edge!=self.upstream:
            if edge and edge==self.second and self.pair_ready():
                # Сохраняем оба открытых потока, очередь и цепочку VP8.
                self.handoffs += 1
            else:
                self.merge.clear()
                if self.playout:
                    if edge and edge[0] in self.lobby.known:
                        self.playout.path += 1
                    else:
                        self.playout.clear()
                self.need_key = True
            self.promoted_parts.clear()
            self.upstream, self.broken = edge, None
        if second!=self.second:
            if edge and edge==self.second:
                self.retry_audio = self.retry_twin
            self.retry_twin = 0.
            self.second, self.failed_second = second, None
        for lane in (edge,second):
            if not lane:
                continue
            parent, token = lane
            if parent not in self.lobby.known:
                self.failure(token)
                continue
            # Счётчики остаются при повторном подключении с тем же билетом.
            if second:
                self.lanes.setdefault(token,list(self.rx.last) if token==edge[1] else [0]*6)
            for part in ("audio","video"):
                slot = token,part
                if slot not in self.readers:
                    pair = warm_pair.get(part) if lane==edge else None
                    self.readers[slot] = self.live.job(self.subscribe(part, parent, token, pair))

    def failure(self, token):
        if self.second and self.second[1]==token:
            self.failed_second = token
        elif self.upstream and self.upstream[1]==token:
            self.broken = token

    async def subscribe(self, part, parent, token, warm=None):
        slot = token,part
        failures = 0
        # В Python 3.10 завершение ввода-вывода может совпасть с cancel().
        # После замены ветви прежняя задача не должна подключиться повторно.
        task = asyncio.current_task()
        while not self.closed and self.readers.get(slot) is task:
            if self.second and self.second[1]==token and not self.extra.allowed():
                self.failure(token)
                return
            writer = began = None
            opening = time.monotonic()
            try:
                promoting = bool(warm)
                pushed = False
                if warm:
                    ((reader,writer),monitor,pushed),warm = warm,None
                    if pushed:
                        require(await asyncio.wait_for(monitor,3) is True)
                    else:
                        # Старый ведущий или промежуточный узел ждёт подтверждения.
                        await asyncio.gather(monitor, return_exceptions=True)
                        if self.closed or self.readers.get(slot) is not task:
                            return
                        writer.write(b"P")
                        await writer.drain()
                else:
                    link = self.control_link
                    if (parent==self.root and self.return_path and link and True in link.writers
                            and (False not in link.writers or failures%2)):
                        reader, writer = await self.reserve_stream(parent)
                    else:
                        reader, writer = await self.lobby.signal_stream(*self.lobby.known[parent])
                    if self.closed or self.readers.get(slot) is not task:
                        return
                    await self.live.send(writer, self.hello(part, ticket=token))
                start = b"A" if pushed else await asyncio.wait_for(reader.readexactly(1), 5)
                if promoting and start == b"K":
                    # Единственный ответ на проверку, уже отправленную до смены ветви.
                    start = await asyncio.wait_for(reader.readexactly(1), 3)
                require(start == b"A")
                if self.closed or self.readers.get(slot) is not task:
                    return
                if part == "video" and part not in self.live.connected:
                    self.need_key = True
                if promoting:
                    self.promoted_parts.add(part)
                    if len(self.promoted_parts) == 2:
                        self.switches += 1
                        self.fast_switches += int(pushed)
                        self.promoted_parts.clear()
                self.trends.pop(token,None)
                self.online[slot] = object()
                self.live.connected.add(part)
                began = time.monotonic()
                if part=="audio":
                    self.opening_audio[token] = opening
                await self.receive(part, reader, writer)
            except Exception:
                if self.closed or self.readers.get(slot) is not task:
                    return
                if began:
                    self.notify_loss(token)
                failures = 1 if began and time.monotonic()-began > 5 else failures+1
                if failures >= 2:
                    self.failure(token)
            finally:
                if part=="audio" and self.opening_audio.get(token)==opening:
                    self.opening_audio.pop(token,None)
                if self.readers.get(slot) is asyncio.current_task():
                    self.online.pop(slot,None)
                    if not any(k==part for _,k in self.online):
                        self.live.connected.discard(part)
                if writer:
                    writer.close()
            if self.closed or self.readers.get(slot) is not task:
                return
            await asyncio.sleep(min(2, .35*failures))

    def audio_recovery(self, token, now):
        # Продвижение резерва открывает новый цикл чтения. Простой до первого
        # пакета нового пути начался ещё на предыдущем проверенном потоке.
        resume = self.upstream and self.upstream[1]==token and self.last_audio_at is not None
        # На длинном пути первые блоки уже могут ждать за подтверждением
        # соединения. Даже при такой пачке читаем не более 100 блоков в секунду.
        guard = AudioRecovery(self.last_audio_at if resume else self.opening_audio.get(token,now))
        guard.retry = self.retry_twin if self.second and token==self.second[1] else self.retry_audio
        return guard

    async def receive(self, part, reader, writer):
        task = asyncio.current_task()
        slot = next(k for k,t in self.readers.items() if t is task)
        token = slot[0]
        audio = part == "audio"
        now = window = time.monotonic()
        mirror = token==self.mirror
        recovery = self.audio_recovery(token,now) if audio and not mirror else None
        if audio:
            if token not in self.audio_windows:
                self.audio_windows[token] = AudioWindow()
            quota = self.audio_windows[token]
        count = volume = 0
        while not self.closed and self.readers.get(slot) is asyncio.current_task():
            header = await asyncio.wait_for(reader.readexactly(HEADER.size), 3 if audio else 5)
            fields = HEADER.unpack(header)
            epoch, track, seq, stamp, key, n = fields
            require(track <= AUDIO and audio == (track == AUDIO) and key <= 1
                    and (n <= 1275 and not key if audio else 3 < n <= MAX_FRAME))
            now = time.monotonic()
            # Не задерживаем звук, раздачу или слияние параллельных ветвей.
            # Ограничения на размер и частоту, проверка и ACK остаются в силе.
            if (not audio and self.view and not self.slots and self.playout
                    and self.upstream and self.upstream[1]==token and not self.second
                    and track==self.selected and epoch==self.rx.epoch):
                delay = self.playout.read_delay(n,now)
                if delay:
                    await asyncio.sleep(delay)
                    if self.closed or self.readers.get(slot) is not task:
                        return
                    now = time.monotonic()
            if recovery:
                twin = self.second and self.second[1]==token
                recovery.retry = self.retry_twin if twin else self.retry_audio
                delay = recovery.pause(now, count, window)
                if delay:
                    if twin:
                        self.retry_twin = recovery.retry
                    else:
                        self.retry_audio = recovery.retry
                    # Держим только заголовок. После разрыва пакеты могут
                    # прийти разом. До нового окна не читаем и не декодируем.
                    await asyncio.sleep(delay)
                    if self.closed or self.readers.get(slot) is not asyncio.current_task():
                        return
                    now = time.monotonic()
            if audio:
                # Пачка после задержки не должна закрывать исправный канал.
                # Не читаем тело следующего блока, пока предыдущее окно
                # заполнено. Ограничение относится и к повторному подключению.
                while pause:=quota.remaining(now):
                    await asyncio.sleep(pause+.001)
                    if self.closed or self.readers.get(slot) is not task:
                        return
                    now = time.monotonic()
                quota.admit(now)
            if now-window >= 1:
                window, count, volume = now, 0, 0
            count += 1
            volume += n
            require(count <= (100 if audio else 170) and volume <= 2800000)
            data = await asyncio.wait_for(reader.readexactly(n+80), 3)
            if self.closed or self.readers.get(slot) is not asyncio.current_task():
                return
            record = header+data
            if mirror:
                if not await self.extra.debit(len(record),False):
                    return
                if self.closed or self.readers.get(slot) is not task or self.mirror!=token:
                    return
                self.mirror_bytes += len(record)
            if self.second:
                self.paired_bytes += len(record)
            if epoch > self.rx.epoch:
                # Управление идёт отдельно от кадров и может прийти чуть позже.
                async def catch_up():
                    while epoch > self.rx.epoch:
                        await self.rx.changed.wait()
                await asyncio.wait_for(catch_up(), 1.5)
            if self.closed or self.readers.get(slot) is not task:
                return
            if self.second and self.second[1]==token:
                if not await self.extra.debit(len(record),False):
                    self.failure(token)
                    return
                if self.closed or self.readers.get(slot) is not task:
                    return
                self.parallel_bytes += len(record)
            last = self.rx.last[track]
            merge = not audio and token in self.lanes and self.selected==track
            lane = self.lanes.get(token)
            if audio and self.supports_mirror and self.extra.maximum:
                # Один строгий счётчик на билет, общий порядок воспроизведения.
                lane = self.voice_lanes.setdefault(token,[0]*6)
            good = self.rx.verify(record, fields, lane, defer=merge)
            if (not mirror and self.predict and not self.slots and self.view and epoch==self.rx.epoch and
                    seq>self.rx.floor[track] and (audio or track==self.selected)):
                # Учитываем и подтверждённую позднюю копию второй ветви.
                if token not in self.trends:
                    self.trends[token] = RouteTrend()
                self.trends[token].observe(time.monotonic(),fields)
            if (good and not audio and self.view and not self.slots and not self.second
                    and self.upstream and token==self.upstream[1] and track!=self.selected):
                self.pending_layer.keep(token,record,fields,last,time.monotonic())
            if merge and good:
                good = self.merge.accept(record, fields, now)
            if not audio:
                writer.write(b"A")
            if not good:
                if (audio and self.return_path and not mirror and self.upstream and
                        self.upstream==[self.root,token] and self.extra.allowed()):
                    # Повторы не попадут в проигрыватель, но заняли полосу.
                    await self.extra.debit(len(record),False)
                if token in self.lanes and epoch==self.rx.epoch and seq>self.rx.floor[track]:
                    self.late_bytes += len(record)
                if not audio:
                    await writer.drain()
                continue
            if mirror:
                self.mirror_wins += 1
            if self.second and self.second[1]==token:
                self.parallel_wins[part] += 1
            # Два читателя не должны поменять порядок выдачи во время drain.
            # Опциональная ветвь всегда заканчивается у зрителя без потомков.
            if self.outputs and (not self.view or (not audio and track != self.selected)):
                if not await self.allowance.debit(len(record), False):
                    self.configure({})
                    self.assign_spares({})
                if self.closed or self.readers.get(slot) is not task:
                    return
            if audio:
                self.last_audio_at = time.monotonic()
            self.forward(record, track, key)
            if self.view and not merge:
                self.present(record, fields, last, now)
            if not audio:
                await writer.drain()

    def present(self, record, fields, last, now):
        _, track, seq, stamp, key, n = fields
        if track == AUDIO:
            self.playout.put("audio", self.rx.open(record, fields))
        elif self.selected == track:
            if seq != last+1:
                self.need_key = True
            if not key and self.need_key:
                return
            picture = self.rx.open(record, fields)
            require(key == self.live.track["keyframe"](picture, self.live.fmt, 2))
            if key:
                require(struct.unpack_from("<HH",picture,6)==self.live.profiles[track][:2])
            self.playout.put("video",picture,stamp,track,key)
            self.count += 1
            self.total += n
            if now-self.started >= 1:
                self.fps = min(120,round(self.count/(now-self.started)))
                self.kbps = min(50000,round(self.total*.008/(now-self.started)))
                self.count = self.total = 0
                self.started = now

    def status(self):
        data = {"relay":{"slots":self.slots, "branches":sum("video" in e.tasks for e in self.outputs.values()),
                         "available":ROOTS if self.source else self.offer()[0],
                         "reason":self.allowance.reason,
                         "prepared":sum(1 for i,t in self.tickets.items() if self.members[i].ready==t)
                             if self.source else int(len(self.primed)==2 and not self.failed_spare),
                         "switched":self.switches, "preventive":self.preventive, "alarms":self.alarms, "parallel":self.pair_ready(),
                         "parallelBytes":self.parallel_bytes, "handoffs":self.handoffs,
                         "only":not self.view, "assigned":bool(self.upstream and self.upstream[0] and not self.broken),
                         "indirect":bool(self.upstream and self.upstream[0]!=self.root),
                         "capacity":AUDIENCE, "waiting":sum(bool(m.view) and i not in self.routes for i,m in self.members.items())}}
        if self.source:
            data["viewers"] = [dict(id=who, level=m.config["quality"], fps=m.fps, kbps=m.kbps,
                audio=m.hearing, indirect=self.routes.get(who,self.root)!=self.root)
                for who,m in self.members.items() if m.view and m.config]
        return data
