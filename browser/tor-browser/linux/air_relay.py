"""Раздача прямого эфира по проверенным соединениям быстрого профиля."""
import asyncio
import hashlib
import json
import re
import secrets
import struct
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
    return dict(config, edge=[reference(edge[1], edge[0]), edge[1]] if edge else None,
                children={reference(token, uid):[token, mask]
                          for uid, (token, mask) in config["children"].items()})


def integer(value, maximum):
    return type(value) is int and 0 <= value <= maximum


async def message(reader):
    async def read():
        size = int.from_bytes(await reader.readexactly(4), "big")
        require(0 < size <= 4096)
        value = json.loads(await reader.readexactly(size))
        require(isinstance(value, dict))
        return value
    return await asyncio.wait_for(read(), 6)


def plan(root, members, avoid):
    """Родителем может стать только уже размещённый доброволец. Циклы исключены."""
    routes, depth, used = {}, {root:0}, {root:0}
    volunteers = []
    # При равных условиях сохраняем порядок подключений. При нехватке мест
    # оставляем очередь, не снимаем ограничение на исходящие потоки.
    for who in sorted(members, key=lambda uid: -members[uid].slots):
        node = members[who]
        candidates = [p for p in volunteers if depth[p] < MAX_DEPTH
                      and used[p] < members[p].slots and (who, p) not in avoid]
        if node.slots and used[root] < ROOTS:
            parent = root
        elif candidates:
            parent = min(candidates, key=lambda p:(depth[p], used[p]/members[p].slots))
        elif used[root] < ROOTS:
            parent = root
        else:
            continue
        routes[who] = parent
        used[parent] += 1
        used[who] = 0
        depth[who] = depth[parent]+1
        if node.slots:
            volunteers.append(who)
    return routes


def masks(routes, selected):
    """Одна копия нужной ступени качества на всё поддерево."""
    needed = {who:1 << selected[who] if who in selected else 0 for who in routes}
    for child in reversed(routes):
        parent = routes[child]
        if parent in needed:
            needed[parent] |= needed[child]
    return needed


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

    def verify(self, record, fields):
        epoch, track, number, _, _, _ = fields
        require(track <= AUDIO and number > 0)
        self.verifier.verify(record[-64:], self.context+record[:-64])
        # Контрольный ответ может обогнать ранее отправленный пакет. Не
        # воспроизводим и не пересылаем его, но сохраняем живое соединение.
        if epoch < self.epoch or number <= self.floor[track]:
            return False
        require(epoch == self.epoch and number > self.last[track])
        self.last[track] = number
        return True

    def open(self, record, fields):
        epoch, track, number, _, _, _ = fields
        require(self.aead is not None and epoch == self.epoch)
        return self.aead.decrypt(struct.pack("!IQ", track, number),
                                 record[HEADER.size:-64], self.context+record[:HEADER.size])


class Member:
    def __init__(self, slots, view, limit, task, viewer):
        self.slots, self.view, self.task = slots, view, task
        self.quality = viewer(limit)
        self.change = asyncio.Event()
        self.change.set()
        self.config = None
        self.fps = self.kbps = 0
        self.hearing = False
        self.delayed = {}


class Output:
    """Раздельные ограниченные очереди. Не ждём сеть в цикле захвата."""
    def __init__(self, token, mask):
        self.token, self.mask = token, mask
        self.audio = asyncio.Queue(8)
        self.frames = deque()
        self.ready = asyncio.Event()
        self.wait_key = 31
        self.size = 0
        self.tasks = {}
        self.closed = False
        self.slow = 0.
        self.cap = 0

    def select(self, mask):
        if self.mask == mask:
            return
        self.wait_key |= mask & ~self.mask
        self.mask = mask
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

    def enqueue(self, record, track, key):
        if track == AUDIO:
            if self.audio.full():
                self.audio.get_nowait()
            self.audio.put_nowait(record)
            return
        bit = 1 << track
        if not self.mask & bit:
            return
        if self.size+len(record) > 256*1024 or len(self.frames) >= 12:
            self.slow = time.monotonic()+1.1
            self.reset_video()
        if key:
            self.wait_key &= ~bit
        if self.wait_key & bit:
            return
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
            while not self.closed:
                data = await self.audio.get()
                require(not reader.at_eof())
                writer.write(data)
                await asyncio.wait_for(writer.drain(), 2)
            return
        pending = deque()
        credit = asyncio.Event()
        credit.set()

        async def transmit():
            while not self.closed:
                await credit.wait()
                await self.ready.wait()
                if not self.frames or not credit.is_set():
                    continue
                record = self.frames.popleft()
                self.size -= len(record)
                if not self.frames:
                    self.ready.clear()
                pending.append((time.monotonic(), len(record)))
                if len(pending) >= 6 or sum(n for _, n in pending) >= 160*1024:
                    credit.clear()
                writer.write(record)
                await asyncio.wait_for(writer.drain(), 3)

        tx = asyncio.create_task(transmit())
        acknowledgements = deque(maxlen=10)
        try:
            while not self.closed:
                data = await asyncio.wait_for(reader.readexactly(1), 12)
                require(data == b"A" and pending)
                sent, _ = pending.popleft()
                now = time.monotonic()
                acknowledgements.append(now)
                if len(self.frames) >= 5 or now-sent > .45 and len(pending) >= 3:
                    self.slow = now+1.1
                    if len(acknowledgements) >= 5:
                        span = acknowledgements[-1]-acknowledgements[0]
                        rate = (len(acknowledgements)-1)/max(.001, span)
                        self.cap = 4 if rate < 12 else 3 if rate < 15 else 2 if rate < 24 else 1
                if len(pending) < (2 if now < self.slow else 6):
                    credit.set()
                else:
                    credit.clear()
        finally:
            tx.cancel()
            await asyncio.gather(tx, return_exceptions=True)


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

    def start(self):
        if self.source:
            self.live.job(self.coordinate())
        else:
            self.live.job(self.follow())

    def close(self):
        self.closed = True
        self.detach()
        self.source = None
        for member in self.members.values():
            member.config = None
            member.task.cancel()
        self.members.clear()

    def detach(self):
        self.upstream = self.rx = self.broken = None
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
        self.forward(packet, track, key)

    def forward(self, packet, track, key):
        for output in self.outputs.values():
            output.enqueue(packet, track, key)

    def configure(self, children):
        require(len(children) <= self.slots)
        for who in list(self.outputs):
            if who not in children or children[who][0] != self.outputs[who].token:
                self.outputs.pop(who).close()
        for who, (token, mask) in children.items():
            require(identifier(who) and identifier(token) and integer(mask, 31) and mask)
            if who not in self.outputs:
                self.outputs[who] = Output(token, mask)
            else:
                self.outputs[who].select(mask)

    def refresh(self):
        # Одна смена ключа на группу одновременных входов. До неё ни один
        # новый зритель не получает ни прежнего ключа, ни разрешения на ветвь.
        if self.joining:
            self.source.rotate()
            self.joining = False
        now = time.monotonic()
        self.avoid = {k:t for k,t in self.avoid.items()
                      if k[0] in self.members and k[1] in self.members
                      and (t > now or k[0] in self.routes)}
        routes = plan(self.root, self.members, self.avoid)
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
        targets = {i:self.members[i].quality.choose(now, pressure[i]) for i in routes if self.members[i].view}
        mapping = self.layers(targets.values())
        selected = {i:mapping[v] for i,v in targets.items()}
        self.demand = set(selected.values()) or {0}
        need = masks(routes, selected)
        tokens, children = {}, {}
        for who, parent in routes.items():
            if not need[who]:
                continue
            token = self.tokens.get(who) if parent == self.routes.get(who) else None
            tokens[who] = token or secrets.token_hex(32)
            children.setdefault(parent, {})[who] = [tokens[who], need[who]]
        if any(self.routes.get(i) != p for i,p in routes.items() if i in tokens):
            self.forced = True
        self.routes, self.tokens = routes, tokens
        self.configure(children.get(self.root, {}))
        for who, m in self.members.items():
            upstream = [routes[who], tokens[who]] if who in tokens else None
            config = dict(epoch=self.source.epoch, edge=upstream, children=children.get(who, {}),
                          quality=selected.get(who), key=self.source.key.hex() if m.view else None)
            if config != m.config:
                m.config = config
                m.change.set()

    async def coordinate(self):
        try:
            while not self.closed:
                if time.monotonic() >= self.source.next:
                    self.source.rotate()
                self.refresh()
                if time.monotonic()-self.last_voice >= .20:
                    self.publish(AUDIO, 0, False, b"")
                await asyncio.sleep(.2)
        except Exception:
            self.live.error = "Раздача остановлена. Запустите трансляцию заново."
            self.live.close()

    async def control(self, who, info, reader, writer, task):
        require(self.source and any(uid == who for uid,_ in self.live.allowed)
                and who not in self.members and len(self.members) < AUDIENCE)
        slots, view, limit = info["slots"], info["view"], info["limit"]
        require(set(info) == {"live","dist","part","source","format","slots","view","limit"}
                and type(view) is bool and type(slots) is int and slots in CAPS
                and (view or slots) and integer(limit, 4))
        member = self.members[who] = Member(slots, view, limit, task, self.viewer)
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
                update = {} if config == previous else assignment(config)
                if previous is None:
                    update.update(public=self.source.public, floor=list(self.source.numbers))
                await asyncio.wait_for(self.live.send(writer, update), 3)
                previous = config
                reply = await message(reader)
                if self.members.get(who) is not member:
                    return
                self.feedback(who, member, reply)
                # Между запросами ответов не ожидаем. Уход посредника
                # обнаруживаем по закрытию TLS, не ждём следующего опроса.
                eof = asyncio.create_task(reader.read(1))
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
                if done:
                    await asyncio.sleep(.04)
        finally:
            if self.members.get(who) is member:
                del self.members[who]
                if not self.closed:
                    if view:
                        self.source.rotate()
                    self.refresh()
            self.live.tasks.discard(task)

    def feedback(self, who, member, reply):
        require(set(reply) == {"limit","busy","broken","missing","fps","kbps","audio","need","slow"}
                and integer(reply["limit"],4) and integer(reply["fps"],120) and integer(reply["kbps"],50000)
                and all(type(reply[k]) is bool for k in ("busy","audio","need")))
        member.fps, member.kbps, member.hearing = reply["fps"], reply["kbps"], reply["audio"]
        q = member.quality
        q.limit = reply["limit"]
        now = time.monotonic()
        if reply["busy"]:
            q.pressure = now+1.05
        q.acknowledge(now, not reply["busy"])
        slow, missing = reply["slow"], reply["missing"]
        require(isinstance(missing, list) and len(missing) <= member.slots and all(identifier(s) for s in missing))
        require(isinstance(slow, dict) and len(slow) <= member.slots
                and all(identifier(s) and integer(v,4) for s,v in slow.items()))
        assigned = member.config["children"]
        member.delayed = {i:(now+1.1,slow[token]) for i,(token,_) in assigned.items() if token in slow}
        for child,(token,_) in assigned.items():
            if token in missing:
                self.avoid[child, who] = now+60
        self.forced |= reply["need"]
        bad = reply["broken"]
        if bad is not None:
            require(identifier(bad))
            if bad == self.tokens.get(who) and self.routes[who] != self.root:
                self.avoid[who, self.routes[who]] = now+60

    async def serve(self, sender, info, reader, writer):
        who, part = sender["id"], info["part"]
        require(not self.closed and self.live.active == info["live"] and self.lobby.route_current()
                and type(info["dist"]) is int and info["dist"] == 1 and info["source"] == self.live.source and info["format"] == self.live.fmt)
        task = asyncio.current_task()
        if part == "control":
            await self.control(who, info, reader, writer, task)
            return
        edge = self.outputs.get(who)
        require(edge and part in ("audio","video") and part not in edge.tasks
                and set(info) == {"dist","live","part","ticket","source","format"}
                and identifier(info["ticket"]) and secrets.compare_digest(info["ticket"],edge.token))
        self.lobby.guests.discard(task)
        self.live.tasks.add(task)
        edge.tasks[part] = task
        try:
            if part == "video":
                edge.reset_video()
                self.forced = True
            else:
                while not edge.audio.empty():
                    edge.audio.get_nowait()
            writer.write(b"A")
            await edge.send_media(part, reader, writer)
        finally:
            edge.tasks.pop(part, None)
            self.live.tasks.discard(task)

    def hello(self, part, **extra):
        return dict(live=self.live.active, dist=1, part=part, source=self.live.source,
                    format=self.live.fmt, **extra)

    async def follow(self):
        delay = .5
        while not self.closed:
            writer = None
            try:
                reader, writer = await self.lobby.signal_stream(*self.lobby.known[self.root])
                await self.live.send(writer, self.hello("control", slots=self.slots,
                                                         view=self.view, limit=self.live.limit))
                while not self.closed:
                    update = await message(reader)
                    if self.closed:
                        return
                    if update:
                        self.apply(update)
                    require(self.rx)
                    delay = .5
                    now = time.monotonic()
                    busy = self.live.busy or self.local.pressure > now
                    need = self.need_key and self.view and self.upstream or any(
                        e.wait_key & e.mask and "video" in e.tasks for e in self.outputs.values())
                    await asyncio.wait_for(self.live.send(writer, dict(
                        limit=self.live.limit, busy=busy, broken=self.broken, fps=self.fps,
                        kbps=self.kbps, missing=self.missing, need=bool(need),
                        slow={e.token:e.cap for e in self.outputs.values() if e.slow > now},
                        audio=not self.live.silent and "audio" in self.live.connected)), 3)
            except Exception:
                pass
            finally:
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
        epoch, key = update["epoch"], update["key"]
        require(integer(epoch, 0xffffffff) and epoch >= self.rx.epoch and epoch > 0
                and (identifier(key) if self.view else key is None))
        if epoch > self.rx.epoch:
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
        self.configure(resolved)
        if level != self.selected:
            self.need_key = True
            self.selected = level
        if edge == self.upstream:
            return
        for task in self.readers.values():
            task.cancel()
        self.readers.clear()
        self.live.connected.clear()
        self.live.preview.queue.clear()
        self.need_key = True
        self.upstream, self.broken = edge, None
        if edge:
            parent, token = edge
            if parent not in self.lobby.known:
                self.broken = token
                return
            for part in ("audio","video"):
                self.readers[part] = self.live.job(self.subscribe(part, parent, token))

    async def subscribe(self, part, parent, token):
        failures = 0
        # В Python 3.10 завершение ввода-вывода может совпасть с cancel().
        # После замены ветви прежняя задача не должна подключиться повторно.
        task = asyncio.current_task()
        while not self.closed and self.readers.get(part) is task:
            writer = began = None
            try:
                reader, writer = await self.lobby.signal_stream(*self.lobby.known[parent])
                if self.closed or self.readers.get(part) is not task:
                    return
                await self.live.send(writer, self.hello(part, ticket=token))
                require(await asyncio.wait_for(reader.readexactly(1), 3) == b"A")
                if self.closed or self.readers.get(part) is not task:
                    return
                if part == "video":
                    self.need_key = True
                    self.live.preview.queue.clear()
                self.live.connected.add(part)
                began = time.monotonic()
                await self.receive(part, reader, writer)
            except Exception:
                if self.closed or self.readers.get(part) is not task:
                    return
                failures = 1 if began and time.monotonic()-began > 5 else failures+1
                if failures >= 2:
                    self.broken = token
            finally:
                if self.readers.get(part) is asyncio.current_task():
                    self.live.connected.discard(part)
                if writer:
                    writer.close()
            if self.closed or self.readers.get(part) is not task:
                return
            await asyncio.sleep(min(2, .35*failures))

    async def receive(self, part, reader, writer):
        audio = part == "audio"
        playout = None
        if audio and self.view:
            buffer = asyncio.StreamReader(limit=16384)
            playout = asyncio.create_task(self.live.play(buffer))
        now = window = time.monotonic()
        count = volume = 0
        try:
            while not self.closed and self.readers.get(part) is asyncio.current_task():
                header = await asyncio.wait_for(reader.readexactly(HEADER.size), 3 if audio else 5)
                fields = HEADER.unpack(header)
                epoch, track, seq, stamp, key, n = fields
                require(track <= AUDIO and audio == (track == AUDIO) and key <= 1
                        and (n <= 1275 and not key if audio else 3 < n <= MAX_FRAME))
                now = time.monotonic()
                if now-window >= 1:
                    window, count, volume = now, 0, 0
                count += 1
                volume += n
                require(count <= (100 if audio else 170) and volume <= 2800000)
                data = await asyncio.wait_for(reader.readexactly(n+80), 3)
                if self.closed or self.readers.get(part) is not asyncio.current_task():
                    return
                record = header+data
                if epoch > self.rx.epoch:
                    # Управление идёт отдельно от кадров и может прийти чуть позже.
                    async def catch_up():
                        while epoch > self.rx.epoch:
                            await self.rx.changed.wait()
                    await asyncio.wait_for(catch_up(), 1.5)
                last = self.rx.last[track]
                good = self.rx.verify(record, fields)
                if not audio:
                    writer.write(b"A")
                    await writer.drain()
                if self.closed or self.readers.get(part) is not asyncio.current_task():
                    return
                if not good:
                    continue
                self.forward(record, track, key)
                if not self.view:
                    continue
                if audio:
                    require(not playout.done() and len(buffer._buffer) <= 16384)
                    if not n:
                        buffer.feed_data(b"\0\0")
                    else:
                        opus = self.rx.open(record, fields)
                        buffer.feed_data(n.to_bytes(2,"big")+opus)
                    require(not playout.done())
                elif self.selected == track:
                    if seq != last+1:
                        self.need_key = True
                    if not key and self.need_key:
                        continue
                    picture = self.rx.open(record, fields)
                    require(key == self.live.track["keyframe"](picture, self.live.fmt, 2))
                    if key:
                        require(struct.unpack_from("<HH",picture,6)==self.live.profiles[track][:2])
                    self.live.preview.put(track, stamp, picture, key)
                    q = self.live.preview.queue
                    self.need_key = q.need_key
                    if q.dropped or len(q.frames)>4:
                        self.local.pressure = now+1.1
                        q.dropped = False
                    self.count += 1
                    self.total += n
                    if now-self.started >= 1:
                        self.fps = min(120,round(self.count/(now-self.started)))
                        self.kbps = min(50000,round(self.total*.008/(now-self.started)))
                        self.count = self.total = 0
                        self.started = now
        finally:
            if playout:
                playout.cancel()
                await asyncio.gather(playout, return_exceptions=True)

    def status(self):
        data = {"relay":{"slots":self.slots, "branches":sum("video" in e.tasks for e in self.outputs.values()),
                         "only":not self.view, "assigned":bool(self.upstream and self.upstream[0] and not self.broken),
                         "indirect":bool(self.upstream and self.upstream[0]!=self.root),
                         "capacity":AUDIENCE, "waiting":len(self.members)-len(self.routes)}}
        if self.source:
            data["viewers"] = [dict(id=who, level=m.config["quality"], fps=m.fps, kbps=m.kbps,
                audio=m.hearing, indirect=self.routes.get(who,self.root)!=self.root)
                for who,m in self.members.items() if m.view and m.config]
        return data
