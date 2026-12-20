"""Автономный проверяющий AltNet. Запускается отдельно от клиента, без ключей почты."""
import argparse
import asyncio
import copy
import datetime
import secrets
import os
from pathlib import Path
import sqlite3
import sys
import time
import zlib

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import NameOID

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from network_names import (LIMIT, LOCAL_LIMIT, client_network, Network, Transport, check, decode, encode, fields,
                           is_hash, parse, signed, text, opened, endpoint, hashed, transition,
                           CHECKPOINT_SIZE, ROSTER_PAGE, PROBE_WORKERS, HANDOVER, PROBE, NOMINATION, verify_group,
                           CONTROL, successor, control_request, HISTORY_BATCH, RECEIPT_BATCH, compact_move, expand_move,
                           compact_receipt, expand_receipt, base_config, read_config)


def public(k):
    return encode(k.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw))


def database(path):
    db = sqlite3.connect(path, timeout=2)
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def initialize(path):
    path.mkdir(mode=0o700, exist_ok=False)
    signer, tls = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    for name, key in [("vote.pem", signer), ("tls.pem", tls)]:
        with (path/name).open("xb") as f:
            f.write(key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))
    identity = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, public(tls))])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(identity).issuer_name(identity).public_key(tls.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(days=1))
            .not_valid_after(now+datetime.timedelta(days=730))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(tls, None))
    (path/"cert.pem").write_bytes(cert.public_bytes(ser.Encoding.PEM))
    key = public(signer)
    db = database(path/"guard.sqlite")
    with db:
        db.executescript("""
        CREATE TABLE identity(key TEXT PRIMARY KEY, network TEXT);
        CREATE TABLE grants(owner TEXT PRIMARY KEY, device TEXT NOT NULL UNIQUE, issued INTEGER NOT NULL);
        CREATE TABLE locks(name TEXT PRIMARY KEY, owner TEXT UNIQUE NOT NULL, until INTEGER NOT NULL, token TEXT NOT NULL);
        CREATE TABLE log(seq INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL, owner TEXT UNIQUE NOT NULL, token TEXT NOT NULL);
        """)
        db.execute("INSERT INTO identity VALUES(?,NULL)", (key,))
    db.close()
    return dict(key=key, tls=encode(cert.public_bytes(ser.Encoding.DER)))


def permissions(path):
    s = path.stat()
    check(path.resolve(strict=True) == path and s.st_uid == os.geteuid() and not s.st_mode & 0o077)


def guard(path, net):
    permissions(path)
    check((path/"guard.sqlite").is_file() and not (path/"guard.sqlite").is_symlink())
    db = database(path/"guard.sqlite")
    check(db.execute("PRAGMA quick_check").fetchall() == [("ok",)])
    key, domain = db.execute("SELECT key,network FROM identity").fetchone()
    check(key in net.members)
    if domain is None:
        with db:
            db.execute("UPDATE identity SET network=? WHERE network IS NULL", (net.root,))
    check(db.execute("SELECT network FROM identity").fetchone() == (net.root,))
    return db, key


def grant(path, net, owner, device, now):
    # После независимой сверки карточки разрешение привязано к одному ключу на 48 часов.
    check(not net.rotating and is_hash(owner) and len(decode(device)) == 32)
    db, _ = guard(path, net)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            check(db.execute("SELECT count(*) FROM grants WHERE issued>?", (now-86400,)).fetchone()[0] < 32)
            check(not db.execute("SELECT 1 FROM log WHERE owner=?", (owner,)).fetchone())
            db.execute("INSERT INTO grants VALUES(?,?,?) ON CONFLICT(owner) DO UPDATE SET issued=excluded.issued "
                       "WHERE grants.device=excluded.device", (owner, device, now))
            check(db.execute("SELECT changes()").fetchone()[0] == 1)
    finally:
        db.close()


def admit(db, owner, device, now):
    # Вызывается внутри той же транзакции, что временный или окончательный голос.
    # Повторный запрос с той же парой не расходует квоту и не продлевает срок.
    db.execute("DELETE FROM grants WHERE issued<?", (now-172800,))
    row = db.execute("SELECT owner,device,issued FROM grants WHERE owner=? OR device=?", (owner, device)).fetchone()
    if row:
        return row[:2] == (owner, device) and row[2] <= now
    for seconds, maximum in ((300, 4), (86400, 32)):
        if db.execute("SELECT count(*) FROM grants WHERE issued>?", (now-seconds,)).fetchone()[0] >= maximum:
            return False
    db.execute("INSERT INTO grants VALUES(?,?,?)", (owner, device, now))
    return True


# Сжимаем только локальные подтверждённые записи по отдельности. Ни ключи,
# ни письма, ни входящие сетевые пакеты через этот декодер не проходят.
def pack(value):
    data = text(value).encode("ascii")
    check(0 < len(data) <= LOCAL_LIMIT)
    return b"ANZ1" + len(data).to_bytes(4, "big") + zlib.compress(data, 6)


def unpack(blob, limit=LIMIT):
    check(type(blob) is bytes and 8 < len(blob) <= limit + 64 and blob[:4] == b"ANZ1")
    size = int.from_bytes(blob[4:8], "big")
    check(0 < size <= limit)
    decoder = zlib.decompressobj()
    try:
        data = decoder.decompress(blob[8:], size + 1)
    except zlib.error as exc:
        raise ValueError("Повреждён архив реестра") from exc
    check(len(data) == size and decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail)
    return parse(data, limit)


def summary(page):
    # Полный набор подписей уже есть в changes. Заголовок сверяем с ним заново.
    return {k: v for k, v in page.items() if k != "proof"}


def snapshot_hash(records):
    return hashed(text(sorted((name, data[0]) for name, data in records.items())))


def control_digest(records, chains):
    if not chains:
        return snapshot_hash(records)
    # Состав подтверждает не только имена, но и все уже состоявшиеся отзывы.
    check(all(name in records and records[name][0] == owner for name, (owner, _) in chains.items()))
    return hashed(text(["altnet-mail-control-snapshot-v1", snapshot_hash(records),
                        sorted((name, hashed(text(chain))) for name, (_, chain) in chains.items())]))


def extend_control(chains, name, owner, token):
    check(is_hash(name) and is_hash(owner))
    bound, prior = chains.get(name, (owner, []))
    check(owner == bound)
    chain = [*prior, token]
    successor(owner, chain)
    chains[name] = (owner, chain)


def read_controls(db, net):
    events = {}
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_control'").fetchone():
        return events
    mark, count = "", 0
    for seq, view, name, owner, token in db.execute(
            "SELECT seq,view,name,owner,token FROM mail_control ORDER BY seq"):
        check(view in net.history and seq == count + 1)
        mark = hashed(text([mark, view, name, owner, token]))
        count += 1
        events.setdefault(view, []).append((name, owner, token))
    check(db.execute("SELECT total,mark FROM mail_tip").fetchall() == [(count, mark)])
    return events


def store_controls(db, view, events):
    check(db.in_transaction)
    total, mark = db.execute("SELECT total,mark FROM mail_tip").fetchone()
    for name, owner, token in events:
        total += 1
        mark = hashed(text([mark, view, name, owner, token]))
        db.execute("INSERT INTO mail_control VALUES(?,?,?,?,?)", (total, view, name, owner, token))
    db.execute("UPDATE mail_tip SET total=?,mark=?", (total, mark))


def closed_interval(net, page):
    # Ровно одна копия подписей. Данные страницы восстанавливаются из
    # решений в исходном порядке. Последнее решение связывает весь интервал.
    view = page["base"]
    moves = []
    for _ in range(CHECKPOINT_SIZE):
        move = compact_move(net, view)
        moves.append(move)
        view = transition(view, net.history[view][move[0]], move[1], move[2])
    check(view == page["head"])
    blob = pack(moves)
    check(unpack(blob, LOCAL_LIMIT) == moves)
    return blob


def close_interval(db, net, page, count):
    height = page["height"]
    blob = closed_interval(net, page)
    db.execute("INSERT OR REPLACE INTO checkpoints VALUES(?,?,?,?)", (height, page["head"], count, blob))
    # В одной транзакции с сохранением блока. В открытом журнале остаётся
    # не более одиннадцати одиночных решений, в том числе после миграции.
    changed = db.execute("DELETE FROM changes WHERE version>? AND version<=?",
                         (height-CHECKPOINT_SIZE, height))
    check(changed.rowcount == CHECKPOINT_SIZE)


def read_archive(db, net, upgrade=False):
    """Проверка из единого снимка SQLite от исходного состава до текущего."""
    check(db.in_transaction)
    schema = db.execute("PRAGMA user_version").fetchone()[0]
    check(schema in (0, 1, 2, 3))

    def read(raw):
        if schema < 2 and type(raw) is str:
            return parse(raw)
        return unpack(raw)

    saved, archive = {}, {}
    raw_bytes = stored_bytes = 0
    closed = []
    if schema == 3:
        for height, head, count, blob in db.execute("SELECT height,head,names,page FROM checkpoints ORDER BY height"):
            check(height == len(net.steps) + CHECKPOINT_SIZE)
            moves = unpack(blob, LOCAL_LIMIT)
            check(type(moves) is list and len(moves) == CHECKPOINT_SIZE)
            for item in moves:
                step = expand_move(net, item)
                net.advance(step)
                raw_bytes += len(text(step))
            check(net.view == head)
            stored_bytes += len(blob)
            closed.append((height, head, count))

    for version, raw in db.execute("SELECT version,step FROM changes ORDER BY version"):
        check(version == len(net.steps) + 1)
        step = read(raw)
        net.advance(step)
        raw_bytes += len(text(step))
        stored_bytes += len(raw)
    if schema == 3:
        check(len(net.checkpoints) == len(closed))
    for name, owner, raw in db.execute("SELECT name,owner,proof FROM saved"):
        proof = read(raw)
        check(type(proof) is list and len(proof) == net.q)
        seen, views = set(), set()
        for token in proof:
            vote = net.ballot(token)
            check((vote["name"], vote["owner"], vote["until"]) == (name, owner, 0))
            seen.add(vote["witness"])
            views.add(vote["net"])
        check(len(seen) == net.q and len(views) == 1 and net.view not in views)
        saved[name] = (owner, proof)
        archive.setdefault(views.pop(), []).append(name)
        raw_bytes += len(text(proof))
        stored_bytes += len(raw)
    records, expected = {}, []
    controls, updates = {}, read_controls(db, net)
    digest = snapshot_hash(records)
    for height, (view, step) in enumerate(net.steps.items(), 1):
        if view in archive:
            archive[view].sort()
            records.update((n, saved[n]) for n in archive[view])
        for event in updates.get(view, []):
            extend_control(controls, *event)
        if view in archive or view in updates:
            digest = control_digest(records, controls)
        check(digest == step["snapshot"])
        if height % CHECKPOINT_SIZE == 0:
            page = net.checkpoints[height // CHECKPOINT_SIZE - 1]
            expected.append((height, page["head"], len(records), page))
            raw_bytes += len(text(page))
    for event in updates.get(net.view, []):
        extend_control(controls, *event)
    net.mail_controls = controls
    check(len(records) == len(saved))
    if schema == 0:
        check(len(net.steps) <= CHECKPOINT_SIZE)
    elif schema == 3:
        check(closed == [item[:3] for item in expected])
    else:
        pages = db.execute("SELECT height,head,names,page FROM checkpoints ORDER BY height")
        for height, head, count, page in expected:
            row = pages.fetchone()
            check(row and row[:3] == (height, head, count))
            data = row[3]
            if schema == 1:
                check(data == text(page))
            else:
                check(text(unpack(data)) == text(summary(page)))
            stored_bytes += len(data)
        check(pages.fetchone() is None)
    tip = (len(net.steps), net.view)
    if schema >= 2:
        check(db.execute("SELECT height,head FROM archive_tip").fetchall() == [tip])
    if upgrade and schema < 2:
        # Только после проверки всех подписей и всех границ меняем формат.
        # При исключении вся операция откатывается вместе с номером схемы.
        if schema == 0:
            db.execute("""CREATE TABLE checkpoints(
                height INTEGER PRIMARY KEY, head TEXT UNIQUE NOT NULL,
                names INTEGER NOT NULL, page BLOB NOT NULL)""")
        def encode_checked(value):
            blob = pack(value)
            check(text(unpack(blob)) == text(value))
            return blob
        db.executemany("UPDATE changes SET step=? WHERE version=?",
                       ((encode_checked(s), i) for i, s in enumerate(net.steps.values(), 1)))
        db.executemany("UPDATE saved SET proof=? WHERE name=?",
                       ((encode_checked(v[1]), n) for n, v in saved.items()))
        db.execute("CREATE TABLE archive_tip(height INTEGER PRIMARY KEY, head TEXT NOT NULL)")
        db.execute("INSERT INTO archive_tip VALUES(?,?)", tip)
    if upgrade and schema < 3:
        for _, _, count, page in expected:
            close_interval(db, net, page, count)
        db.execute("PRAGMA user_version=3")
    return saved, archive, raw_bytes, stored_bytes


class Witness:
    def __init__(self, path, net):
        self.net = net
        self.db, self.key = guard(path, net)
        self.signer = ser.load_pem_private_key((path/"vote.pem").read_bytes(), password=None)
        check(public(self.signer) == self.key)
        self.vetted = set(net.candidates())
        self.ratings = {}
        self.load_pool()
        for seq, name, owner, token in self.db.execute("SELECT seq,name,owner,token FROM log"):
            v = net.ballot(token)
            check(v == dict(self.value(name, owner, 0, seq, v.get("epoch", 0)), net=v["net"]))
        self.restore(path)

    def load_pool(self):
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS mail_control(seq INTEGER PRIMARY KEY, view TEXT NOT NULL, name TEXT NOT NULL,
          owner TEXT NOT NULL, token TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS mail_changes ON mail_control(view,seq);
        CREATE TABLE IF NOT EXISTS mail_tip(total INTEGER PRIMARY KEY, mark TEXT NOT NULL);
        INSERT INTO mail_tip SELECT 0,'' WHERE NOT EXISTS (SELECT 1 FROM mail_tip) AND NOT EXISTS (SELECT 1 FROM mail_control);
        CREATE TABLE IF NOT EXISTS reliability(key TEXT PRIMARY KEY, history TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS learned(key TEXT PRIMARY KEY, view TEXT NOT NULL, row TEXT NOT NULL, proof TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS reserve(view TEXT, key TEXT, proof TEXT NOT NULL, PRIMARY KEY(view,key));
        CREATE TABLE IF NOT EXISTS seals(view TEXT PRIMARY KEY, proposal TEXT NOT NULL, signature TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS changes(version INTEGER PRIMARY KEY, step TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS saved(name TEXT PRIMARY KEY, owner TEXT UNIQUE NOT NULL, proof TEXT NOT NULL);
        """)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.saved, self.archive, _, _ = read_archive(self.db, self.net, upgrade=True)
        self.controls = self.net.mail_controls
        del self.net.mail_controls
        for key, view, raw, proof in self.db.execute("SELECT key,view,row,proof FROM learned"):
            row = parse(raw)
            check(row["key"] == key and view in self.net.history)
            verify_group(NOMINATION, hashed(text([view, endpoint(row)])), parse(proof), self.net.history[view])
            self.net.validate_row(row)
            self.net.remember(row)
        with self.db:
            self.db.execute("DELETE FROM reserve WHERE view<>?", (self.net.view,))
            promoted = [(s["row"]["key"],) for s in self.net.steps.values()]
            self.db.executemany("DELETE FROM reliability WHERE key=?", promoted)
            self.db.executemany("DELETE FROM learned WHERE key=?", promoted)
        self.reset_watch()

    def reset_watch(self):
        self.health, self.ready, self.offer = {}, set(), None
        self.positions = {}
        self.last_poll = None
        self.current = True
        self.seal = self.db.execute("SELECT proposal,signature FROM seals WHERE view=?", (self.net.view,)).fetchone()
        if self.seal:
            self.offer = parse(self.seal[0])
            change = transition(self.net.view, self.offer["old"], self.net.members[self.offer["key"]],
                                self.offer["snapshot"])
            check(opened(self.seal[1], HANDOVER, "witness", [self.key]) == dict(witness=self.key, change=change))
        for key, raw in self.db.execute("SELECT key,proof FROM reserve WHERE view=?", (self.net.view,)):
            check(key in self.net.candidates())
            verify_group(NOMINATION, self.nomination(key), parse(raw), self.net.keys)
            self.ready.add(key)
        self.endorse = {}
        self.cache = None

    def nomination(self, key):
        return hashed(text([self.net.view, endpoint(self.net.members[key])]))

    def digest(self, records):
        return control_digest(records, self.controls)

    def checkpoint(self):
        # Учитываем только окончательные подписи одного состава. Один неполный
        # собственный голос запрещает подтверждать потенциально усечённый снимок.
        stamp = (self.copy.total_changes, self.db.total_changes)
        if self.cache and self.cache[0] == stamp:
            return self.cache[1:]
        records = dict(self.saved)
        groups = {}
        for name, owner, token in self.copy.execute("SELECT name,owner,token FROM votes"):
            if name in self.saved:
                continue
            vote = self.net.ballot(token)
            if vote["net"] == self.net.view:
                groups.setdefault((name, owner), []).append(token)
        for (name, owner), proof in groups.items():
            if len(proof) >= self.net.q:
                check(name not in records)
                records[name] = (owner, proof[:self.net.q])
        check(len({data[0] for data in records.values()}) == len(records))
        complete = all(name in records and records[name][0] == owner
                       for name, owner in self.db.execute("SELECT name,owner FROM log"))
        # Индекс мог быть утерян. Пока не восстановлена привязка всех
        # действующих отзывов к зарегистрированным именам, голосовать нельзя.
        complete = complete and all(n in records and records[n][0] == o for n, (o, _) in self.controls.items())
        self.cache = (stamp, self.digest(records) if complete else None, records)
        return self.cache[1:]

    def seal_once(self, offer):
        old, key, snapshot = offer["old"], offer["key"], offer["snapshot"]
        check(self.key in self.net.keys and self.key != old and old in self.net.keys)
        check(key in self.ready and key in self.net.candidates() and is_hash(snapshot))
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            check(self.checkpoint()[0] == snapshot)
            change = transition(self.net.view, old, self.net.members[key], snapshot)
            token = signed(self.signer, HANDOVER, dict(witness=self.key, change=change))
            self.db.execute("INSERT INTO seals VALUES(?,?,?)", (self.net.view, text(offer), token))
        self.seal, self.offer = (text(offer), token), offer

    def install(self, step):
        # Один состав может запечатать только один переход. Даже отставший
        # экземпляр не начинает голосовать без всех прежних свидетельств.
        self.net.verify_step(step)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            snapshot, records = self.checkpoint()
            check(snapshot == step["snapshot"])
            self.commit_step(step, records)

    def commit_step(self, step, records, controls=None):
        if controls is None:
            controls = self.controls
        check(self.db.in_transaction)
        added = sorted(records.keys() - self.saved.keys())
        self.db.executemany("INSERT INTO saved VALUES(?,?,?)",
                            ((n, records[n][0], pack(records[n][1])) for n in added))
        height = len(self.net.steps)+1
        self.db.execute("INSERT INTO changes VALUES(?,?)", (height, pack(step)))
        head = self.net.verify_step(step)
        updated = self.db.execute("UPDATE archive_tip SET height=?,head=? WHERE height=? AND head=?",
                                  (height, head, height-1, self.net.view))
        check(updated.rowcount == 1)
        if height % CHECKPOINT_SIZE == 0:
            # Право голоса и новая граница вступают в силу только после COMMIT.
            staged = copy.deepcopy(self.net)
            staged.advance(step)
            page = staged.checkpoints[-1]
            check(page["snapshot"] == control_digest(records, controls))
            close_interval(self.db, staged, page, len(records))
        # Допуски предыдущих составов уже недействительны. Решения о
        # переходах и собственные запреты повторного голосования сохраняются.
        self.db.execute("DELETE FROM reserve WHERE view<>?", (head,))
        self.db.execute("DELETE FROM reliability WHERE key=?", (step["row"]["key"],))
        self.db.execute("DELETE FROM learned WHERE key=?", (step["row"]["key"],))
        self.db.execute("DELETE FROM locks")
        self.db.commit()
        self.archive[self.net.view] = added
        self.saved = records
        self.controls = controls
        self.net.advance(step)
        self.reset_watch()
        self.current = False

    def receipt_page(self, view, offset):
        # Защищённые свидетельства остаются у новых составов и после потери
        # воспроизводимого индекса. Старый секретный ключ для передачи не нужен.
        check(view in self.net.steps and type(offset) is int and 0 <= offset < 2**53)
        names = self.archive.get(view, ())
        return [self.saved[n][1] for n in names[offset:offset+4]]

    def verify_receipt(self, proof):
        check(type(proof) is list and len(proof) == self.net.q)
        pair, seen = None, set()
        for token in proof:
            vote = self.net.ballot(token)
            check(vote["net"] == self.net.view and vote["until"] == 0 and vote["witness"] not in seen)
            seen.add(vote["witness"])
            match = vote["name"], vote["owner"]
            check(pair is None or pair == match)
            pair = match
        return pair

    async def catch_up(self, transport, peer, step):
        # Копия с одного узла допустима лишь с пятью исходными подписями
        # каждой записи и совпадением подписанного снимка целиком.
        self.net.verify_step(step)
        if self.checkpoint()[0] == step["snapshot"]:
            self.install(step)
            return
        view = self.net.view
        records = dict(self.saved)
        previous = ""
        offset = 0
        while True:
            page = await transport.call(peer, dict(op="receipts", version=view, offset=offset))
            check(view == self.net.view)
            if type(page) is dict:
                fields(page, "batch", "more")
                batch, more = page["batch"], page["more"]
                check(type(batch) is list and len(batch) <= RECEIPT_BATCH and type(more) is bool)
                check(not more or batch)
                page = [expand_receipt(self.net, view, item) for item in batch]
            else:
                check(type(page) is list and len(page) <= 4)
                more = len(page) == 4
            for proof in page:
                name, owner = self.verify_receipt(proof)
                check(name > previous and name not in records)
                records[name] = (owner, proof)
                previous = name
                offset += 1
            if not more:
                break
        check(len({data[0] for data in records.values()}) == len(records))
        controls, extra = self.controls.copy(), []
        if control_digest(records, controls) != step["snapshot"]:
            cursor = 0
            while True:
                page = await transport.call(peer, dict(op="controls", version=view, offset=cursor))
                extra.extend(self.merge_controls(view, records, controls, page))
                cursor += len(page)
                check(cursor <= 63 * len(records))
                if len(page) < 32:
                    break
        check(control_digest(records, controls) == step["snapshot"])
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            check(all(n in records and records[n][0] == o for n, o in self.db.execute("SELECT name,owner FROM log")))
            # Повторно сверяем состояние после сетевой паузы.
            check(self.net.view == view and all(n in controls and controls[n][1][:len(chain)] == chain
                                               for n, (_, chain) in self.controls.items()))
            check(not self.seal or self.offer["snapshot"] == step["snapshot"])
            for name, owner, token in extra:
                if token not in self.controls.get(name, (owner, []))[1]:
                    store_controls(self.db, view, [(name, owner, token)])
            self.commit_step(step, records, controls)

    def learn(self, entry):
        # Один сосед может доставить решение, но не может самостоятельно добавить маршрут.
        fields(entry, "row", "signatures")
        row, proof = entry["row"], entry["signatures"]
        key = row["key"]
        check(key not in self.net.members)
        verify_group(NOMINATION, hashed(text([self.net.view, endpoint(row)])), proof, self.net.keys)
        self.net.validate_row(row)
        with self.db:
            self.db.execute("INSERT INTO learned VALUES(?,?,?,?)", (key, self.net.view, text(row), text(proof)))
            self.db.execute("INSERT INTO reserve VALUES(?,?,?)", (self.net.view, key, text(proof)))
        self.net.remember(row)
        self.ready.add(key)

    @staticmethod
    def missing(keys, known, after):
        # Включаем зазор до первого ключа и хвост за последней полной порцией.
        upper = known[-1] if len(known) == ROSTER_PAGE else None
        return sorted(k for k in keys.difference(known) if k > after and (upper is None or k <= upper))

    def recommend(self, known, after=""):
        for key in self.missing(self.ready, known, after):
            raw, = self.db.execute("SELECT proof FROM reserve WHERE view=? AND key=?",
                                   (self.net.view, key)).fetchone()
            return dict(row=self.net.members[key], signatures=parse(raw))

    def observe(self, reports, snapshot):
        # Оценки пользователей и публикаций не связаны с ключами служб.
        # Одна локальная выборка на опрос, окно ограничено и переживает рестарт.
        if not snapshot:
            self.ratings = {}
            return
        window = 12 if self.net.period == 60 else 2880
        self.ratings = {}
        with self.db:
            for key in self.net.candidates():
                mark = "0" if key not in reports else "2" if reports[key]["snapshot"] == snapshot else "1"
                row = self.db.execute("SELECT history FROM reliability WHERE key=?", (key,)).fetchone()
                before = row[0] if row else ""
                history = (before+mark)[-window:]
                if history != before:
                    self.db.execute("INSERT OR REPLACE INTO reliability VALUES(?,?)", (key, history))
                online = len(history) - history.count("0")
                availability = 100*online // len(history)
                consistency = 100*history.count("2") // max(1, online)
                if availability >= 90 and consistency >= 90:
                    self.ratings[key] = (availability+consistency)//2

    def introductions(self, known, after=""):
        # Представлять добровольца могут только те, кто независимо закрепил
        # его ключ и маршруты. Автоматически полученные рекомендации не пересылаются.
        return [dict(row=self.net.members[k], token=self.endorse[k])
                for k in self.missing(self.vetted.intersection(self.endorse), known, after)[:2]]

    def discover(self, reports):
        if self.key not in self.net.keys:
            return
        proposed = {}
        for peer, report in reports.items():
            items = report.get("introductions")
            if peer not in self.net.keys or type(items) is not list or len(items) > 2:
                continue
            for item in items:
                try:
                    fields(item, "row", "token")
                    row = item["row"]
                    if row["key"] in self.net.members:
                        continue
                    digest = hashed(text([self.net.view, endpoint(row)]))
                    check(opened(item["token"], NOMINATION, "witness", [peer]) ==
                          dict(witness=peer, change=digest))
                    proposed.setdefault(digest, (row, set()))[1].add(peer)
                except (KeyError, ValueError, TypeError, InvalidSignature):
                    continue
        for row, sponsors in proposed.values():
            if len(sponsors) < 2:
                continue
            try:
                self.net.validate_row(row)
                self.net.remember(row)
            except (KeyError, ValueError, TypeError):
                continue

    def rank(self, key, voters):
        # Самооценка кандидата не учитывается. При разных локальных оценках
        # учитываем медиану наблюдений действующих служб, затем порядок ключей.
        scores = []
        for v in voters.values():
            ratings = v.get("ratings")
            if type(ratings) is dict:
                score = ratings.get(key)
                if type(score) is int and 90 <= score <= 100:
                    scores.append(score)
        if len(scores) < self.net.q:
            return 0
        return sorted(scores)[(len(scores)-1)//2]

    def monitor(self, challenge):
        check(is_hash(challenge))
        return dict(view=self.net.view, snapshot=self.checkpoint()[0], offer=self.offer,
                    seal=self.seal[1] if self.seal else None, endorse=self.endorse, ratings=self.ratings,
                    proof=signed(self.signer, PROBE, dict(witness=self.key, nonce=challenge)))

    def evaluate(self, reports, now):
        net = self.net
        # Монотонное время, без зачёта сна, перезагрузок или пауз наблюдения.
        lab = net.period == 60
        probation, outage, gap = (6, 24, 10) if lab else (86400, 7*86400, 180)
        if self.last_poll is None or not 0 <= now-self.last_poll <= gap:
            self.health.clear()
        self.last_poll = now
        for key in net.keys + net.candidates():
            live = key in reports
            if key not in self.health or self.health[key][0] != live:
                self.health[key] = (live, now)
        if self.key not in net.keys:
            return
        self.current = len(set(reports).intersection(net.keys)) >= net.q
        snapshot, _ = self.checkpoint()
        self.observe(reports, snapshot)
        eligible = [k for k in net.candidates() if k in self.ratings and k in reports and snapshot
                    and reports[k]["snapshot"] == snapshot and now-self.health[k][1] >= probation]
        self.endorse = {k: self.endorse.get(k) or signed(self.signer, NOMINATION, dict(witness=self.key, change=self.nomination(k)))
                        for k in eligible}
        voters = {k: r for k, r in reports.items() if k in net.keys}
        for key in eligible:
            if key in self.ready:
                continue
            signatures = self.matching(voters, NOMINATION, self.nomination(key), key)
            if len(signatures) >= net.q:
                with self.db:
                    if key not in self.vetted:
                        self.db.execute("INSERT OR IGNORE INTO learned VALUES(?,?,?,?)",
                                        (key, net.view, text(net.members[key]), text(signatures[:net.q])))
                    self.db.execute("INSERT INTO reserve VALUES(?,?,?)", (net.view, key, text(signatures[:net.q])))
                self.ready.add(key)
        missing = [k for k in net.keys if k not in reports and now-self.health[k][1] >= outage]
        ranked = [(self.rank(k, voters), k) for k in eligible if k in self.ready]
        replacements = [k for score, k in sorted(ranked, key=lambda x: (-x[0], x[1])) if score]
        if not self.seal:
            self.offer = None
            if not missing or not replacements:
                return
            self.offer = dict(old=missing[0], key=replacements[0], snapshot=snapshot)
            if sum(r.get("offer") == self.offer for r in voters.values()) >= net.q:
                self.seal_once(self.offer)
        if self.seal:
            old, key = self.offer["old"], self.offer["key"]
            change = transition(net.view, old, net.members[key], self.offer["snapshot"])
            signatures = self.matching(voters, HANDOVER, change)
            if len(signatures) >= net.q:
                self.install(dict(old=old, row=net.members[key], snapshot=self.offer["snapshot"],
                                  signatures=signatures[:net.q]))

    @staticmethod
    def matching(voters, kind, change, candidate=None):
        result = []
        for key, report in voters.items():
            try:
                token = report["endorse"].get(candidate) if candidate else report["seal"]
                if token and opened(token, kind, "witness", [key]) == dict(witness=key, change=change):
                    result.append(token)
            except (InvalidSignature, ValueError, TypeError, KeyError, AttributeError):
                continue
        return result

    def restore(self, path):
        target = path/"replica.sqlite"
        if target.exists():
            # Сбросить можно только воспроизводимый индекс. Журнал собственных голосов незаменим.
            db = sqlite3.connect(target, timeout=2)
            try:
                db.execute("PRAGMA trusted_schema=OFF")
                check(db.execute("PRAGMA quick_check").fetchall() == [("ok",)])
                pos = {}
                for key, seq, name, owner, token in db.execute("SELECT * FROM votes ORDER BY witness,seq"):
                    check(seq == pos.get(key, 0)+1)
                    pos[key] = seq
                    v = self.net.ballot(token)
                    check((v["witness"], v["seq"], v["name"], v["owner"]) == (key, seq, name, owner))
            except (ValueError, KeyError, TypeError, sqlite3.DatabaseError, InvalidSignature):
                db.close()
                for suffix in ("", "-journal", "-wal", "-shm"):
                    old = Path(str(target)+suffix)
                    if old.exists():
                        old.rename(path/("replica-damaged"+suffix))
            finally:
                db.close()
        self.copy = database(target)
        with self.copy:
            self.copy.executescript("""
            CREATE TABLE IF NOT EXISTS votes(witness TEXT, seq INTEGER, name TEXT, owner TEXT, token TEXT,
              PRIMARY KEY(witness,seq), UNIQUE(witness,name), UNIQUE(witness,owner));
            CREATE INDEX IF NOT EXISTS lookup ON votes(name,owner);
            """)
        head = self.db.execute("SELECT coalesce(max(seq),0) FROM log").fetchone()[0]
        if self.cursor(self.key) > head:
            self.close()
            raise ValueError("Журнал голосов старее проверенной копии. Подписание запрещено")
        self.import_local()

    def close(self):
        self.copy.close()
        self.db.close()

    def value(self, name, owner, until, seq=0, epoch=0):
        return dict(net=self.net.view, witness=self.key, name=name, owner=owner, until=until, seq=seq,
                    **({"epoch": epoch} if self.net.rotating else {}))

    def cursor(self, key):
        return self.copy.execute("SELECT coalesce(max(seq),0) FROM votes WHERE witness=?", (key,)).fetchone()[0]

    def page(self, after):
        check(type(after) is int and 0 <= after < 2**53)
        return self.db.execute("SELECT seq,token FROM log WHERE seq>? ORDER BY seq LIMIT 12", (after,)).fetchall()

    def absorb(self, key, page):
        check(type(page) is list and len(page) <= 12)
        seq = self.cursor(key)
        with self.copy:
            for index, token in page:
                check(type(index) is int and index == seq+1)
                v = self.net.ballot(token)
                check(v["witness"] == key and v["until"] == 0 and v["seq"] == index)
                self.copy.execute("INSERT INTO votes VALUES(?,?,?,?,?)", (key, index, v["name"], v["owner"], token))
                seq = index

    def import_local(self):
        while batch := self.page(self.cursor(self.key)):
            self.absorb(self.key, batch)

    def answer(self, name):
        if name in self.saved:
            return self.saved[name][1]
        rows = self.copy.execute("SELECT owner,token FROM votes WHERE name=?", (name,))
        votes = {}
        for owner, token in rows:
            votes.setdefault((self.net.ballot(token)["net"], owner), []).append(token)
        return next((v[:self.net.q] for v in votes.values() if len(v) >= self.net.q), [])

    def control(self, mark, request):
        check(self.net.rotating and self.key in self.net.keys and self.current and not self.seal)
        control_request(self.net, mark, request)
        owner, chain = request["owner"], request["chain"]
        proof = self.answer(mark)
        check(proof and self.net.ballot(proof[0])["owner"] == owner)
        bound, current = self.controls.get(mark, (owner, []))
        check(owner == bound)
        if chain and chain != current:
            # Строгое продолжение. Первая подпись старой копии не может
            # переписать уже принятую цепочку даже с тем же корневым ключом.
            check(len(chain) > len(current) and chain[:len(current)] == current)
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                store_controls(self.db, self.net.view, [(mark, owner, t) for t in chain[len(current):]])
            self.controls[mark] = owner, chain
            current = chain
        return signed(self.signer, CONTROL, dict(net=self.net.view, name=mark, owner=owner, witness=self.key,
                      nonce=request["nonce"], writer=successor(owner, current) if current else "",
                      head=hashed(text(current)) if current else ""))

    def control_page(self, view, offset):
        check(view in self.net.history and type(offset) is int and 0 <= offset < 2**53)
        return self.db.execute("SELECT name,owner,token FROM mail_control WHERE view=? ORDER BY seq LIMIT 32 OFFSET ?",
                               (view, offset)).fetchall()

    def merge_controls(self, view, records, state, page):
        check(self.net.view == view and type(page) is list and len(page) <= 32)
        added = []
        for row in page:
            check(type(row) is list and len(row) == 3)
            name, owner, token = row
            check(name in records and records[name][0] == owner)
            if name in state and token in state[name][1]:
                continue
            extend_control(state, name, owner, token)
            added.append(row)
        return added

    async def sync_controls(self, transport, peer, view, count):
        check(type(count) is int and 0 <= count < 2**53)
        offset = self.positions.get(peer, 0)
        if self.seal or not count or offset >= count:
            return
        page = await transport.call(peer, dict(op="controls", version=view, offset=offset))
        check(view == self.net.view and not self.seal)
        state = self.controls.copy()
        added = self.merge_controls(view, self.checkpoint()[1], state, page)
        if added:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                store_controls(self.db, view, added)
            self.controls = state
        self.positions[peer] = offset + len(page)

    def handle(self, request, now, member=False):
        op = request["op"]
        if op == "control":
            fields(request, "op", "name", "view", "request")
            check(request["view"] == self.net.view)
            return self.control(request["name"], request["request"])
        if op == "controls":
            fields(request, "op", "version", "offset")
            check(member)
            return self.control_page(request["version"], request["offset"])
        compact = "compact" in request and op in ("receipts", "entrances")
        if compact:
            check(type(request["compact"]) is int and request["compact"] == 1)
            request = {k: v for k, v in request.items() if k != "compact"}
        if op == "receipts":
            fields(request, "op", "version", "offset")
            check(member)
            view, offset = request["version"], request["offset"]
            if not compact:
                return self.receipt_page(view, offset)
            check(view in self.net.steps and type(offset) is int and 0 <= offset < 2**53)
            names = self.archive.get(view, ())
            batch, size = [], 64
            for name in names[offset:offset+RECEIPT_BATCH]:
                item = compact_receipt(self.net, view, name, *self.saved[name])
                size += len(text(item))+1
                if size >= LIMIT:
                    break
                batch.append(item)
            more = offset+len(batch) < len(names)
            check(not more or batch)
            return dict(batch=batch, more=more)
        if op == "sync":
            fields(request, "op", "after", "source")
            after, source = request["after"], request["source"]
            check(member and source in self.net.members and type(after) is int and 0 <= after < 2**53)
            if source == self.key:
                return self.page(after)
            return self.copy.execute("SELECT seq,token FROM votes WHERE witness=? AND seq>? ORDER BY seq LIMIT 12",
                                     (source, after)).fetchall()
        if op == "monitor":
            check(member and self.net.rotating)
            fields(request, "op", "view", "nonce", "known", *(["after"] if "after" in request else []))
            known, after = request["known"], request.get("after", "")
            check(type(after) is str and (not after or len(decode(after)) == 32))
            check(type(known) is list and len(known) <= ROSTER_PAGE)
            check(all(type(k) is str and len(decode(k)) == 32 and k > after for k in known))
            check(known == sorted(set(known)))
        view = request.get("view", self.net.root)
        if op == "entrances":
            fields(request, "op", "view")
            check(self.net.rotating)
            if view == self.net.view:
                return dict(moves=[])
        if view != self.net.view:
            check(view in self.net.steps)
            if op == "monitor":
                return dict(move=self.net.steps[view])
            # Уложить проверяемый префикс истории в один ответ, без нового
            # обращения через Tor за каждым последующим составом.
            parents = list(self.net.steps)
            steps, size = [], 32
            start = parents.index(view)
            for parent in parents[start:start+(HISTORY_BATCH if compact else CHECKPOINT_SIZE)]:
                entry = compact_move(self.net, parent) if compact else self.net.steps[parent]
                size += len(text(entry))+1
                if size >= LIMIT:
                    break
                steps.append(entry)
            check(steps)
            return dict(series=steps) if compact else dict(moves=steps)
        if op == "monitor":
            reply = self.monitor(request["nonce"])
            for field in ("endorse", "ratings"):
                reply[field] = {k: reply[field][k] for k in known if k in reply[field]}
            total = self.db.execute("SELECT COUNT(*) FROM mail_control WHERE view=?", (self.net.view,)).fetchone()[0]
            return dict(reply, controls=total, entry=self.recommend(known, after), introductions=self.introductions(known, after))
        if "view" in request:
            request = {k: v for k, v in request.items() if k != "view"}
        if op == "get":
            fields(request, "op", "name")
            name = request["name"]
            check(is_hash(name))
        else:
            check(op in ("request", "commit"))
            fields(request, "op", "ticket", *(["proof"] if op == "commit" else []))
            claim = self.net.ticket(request["ticket"], now)
            name, owner, until = claim["name"], claim["owner"], claim["until"]
        proof = self.answer(name)
        if proof:
            return dict(state="record", votes=proof)
        db = self.db
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT token FROM log WHERE name=?", (name,)).fetchone()
            if row:
                return dict(state="record", votes=[row[0]])
            if op == "get":
                return dict(state="unknown", votes=[])
            if db.execute("SELECT 1 FROM log WHERE owner=? UNION ALL SELECT 1 FROM saved WHERE owner=?",
                          (owner, owner)).fetchone():
                return dict(state="used", votes=[])
            epoch = self.net.epoch(now)
            if not self.current or self.seal or not self.net.active(self.key, epoch):
                return dict(state="standby", votes=[])
            if op == "commit":
                self.net.attest(request["proof"], claim)
            if not self.net.rotating and not db.execute(
                    "SELECT 1 FROM grants WHERE owner=? AND device=? AND issued BETWEEN ? AND ?",
                    (owner, claim["device"], now-172800, now)).fetchone():
                return dict(state="denied", votes=[])
            db.execute("DELETE FROM locks WHERE until<=?", (now,))
            if op == "request":
                lock = db.execute("SELECT name,owner,until,token FROM locks WHERE owner=? OR name=?", (owner, name)).fetchone()
                if lock:
                    if lock[:2] != (name, owner) or lock[2] > until:
                        return dict(state="busy", votes=[])
                    if lock[2] == until and self.net.ballot(lock[3]).get("epoch", 0) == epoch:
                        return dict(state="ready", votes=[lock[3]])
                    # Только свежая подпись того же допущенного владельца для того же имени.
                if self.net.rotating and not admit(db, owner, claim["device"], now):
                    return dict(state="denied", votes=[])
                if lock:
                    db.execute("DELETE FROM locks WHERE name=? AND owner=?", (name, owner))
                token = signed(self.signer, self.net.vote_type, self.value(name, owner, until, epoch=epoch))
                db.execute("INSERT INTO locks VALUES(?,?,?,?)", (name, owner, until, token))
                return dict(state="ready", votes=[token])
            if self.net.rotating and not admit(db, owner, claim["device"], now):
                return dict(state="denied", votes=[])
            seq = db.execute("SELECT coalesce(max(seq),0)+1 FROM log").fetchone()[0]
            token = signed(self.signer, self.net.vote_type, self.value(name, owner, 0, seq, epoch))
            db.execute("INSERT INTO log(name,owner,token) VALUES(?,?,?)", (name, owner, token))
            db.execute("DELETE FROM locks WHERE owner=? OR name=?", (owner, name))
        # Никакой подписи наружу до успешной фиксации транзакции.
        self.import_local()
        return dict(state="record", votes=[token])


async def probe_pool(witness, transport, view):
    # Страницы определяет запрашивающая служба. Сосед не может навязать
    # бесконечное продолжение. Пропущенные карточки ищем и между страницами.
    net = witness.net
    known = net.candidates()
    voters = set(net.keys)
    peers = list(dict.fromkeys(net.keys + sorted(net.seeds) + (known if witness.key in voters else [])))
    queue = iter(k for k in peers if k != witness.key)
    result = {}

    async def probe(key):
        merged, pages = None, []
        for offset in range(0, len(known)+1, ROSTER_PAGE):
            batch = known[offset:offset+ROSTER_PAGE]
            nonce = secrets.token_hex(32)
            request = dict(op="monitor", view=view, nonce=nonce, known=batch)
            if offset:
                request["after"] = known[offset-1]
            response = await transport.call(key, request)
            if "move" in response:
                return dict(move=response["move"])
            check(response["view"] == view)
            check(opened(response["proof"], PROBE, "witness", [key]) == dict(witness=key, nonce=nonce))
            check(response["snapshot"] is None or is_hash(response["snapshot"]))
            if merged is None:
                merged = {k: response[k] for k in ("view", "snapshot", "offer", "seal", "proof")}
                merged.update(endorse={}, ratings={}, pages=pages)
                if key in voters and response.get("controls") and response["snapshot"] != witness.checkpoint()[0]:
                    try:
                        await witness.sync_controls(transport, key, view, response["controls"])
                    except (ValueError, KeyError, TypeError, InvalidSignature, OSError, asyncio.IncompleteReadError, asyncio.TimeoutError):
                        pass
            elif any(merged[k] != response[k] for k in ("snapshot", "offer", "seal")):
                # На границе перехода не смешиваем разновременные голоса.
                break
            if key not in voters:
                break
            for field in ("endorse", "ratings"):
                data = response[field]
                check(type(data) is dict and len(data) <= ROSTER_PAGE)
                merged[field].update((k, data[k]) for k in batch if k in data)
            items = response["introductions"]
            check(type(items) is list and len(items) <= 2)
            pages.append(dict(entry=response["entry"], introductions=items))
        return merged

    async def worker():
        for key in queue:
            try:
                result[key] = await probe(key)
            except Exception:
                continue

    await asyncio.gather(*(worker() for _ in range(PROBE_WORKERS)))
    return result


async def supervise(witness, transport, refresh):
    net = witness.net
    while witness.key not in net.retired:
        view = net.view
        replies = await probe_pool(witness, transport, view)
        reports = {witness.key: witness.monitor(secrets.token_hex(32))}
        for key, reply in replies.items():
            if "move" in reply:
                try:
                    await witness.catch_up(transport, key, reply["move"])
                    # У новой службы уже есть проверенные решения из выпуска.
                    # Докачиваем квитанции по тому же защищённому соединению с узлом.
                    while net.view in net.bootstrap and witness.key not in net.retired:
                        await witness.catch_up(transport, key, net.bootstrap[net.view])
                    break
                except (ValueError, KeyError, TypeError, InvalidSignature, OSError, asyncio.IncompleteReadError):
                    if view != net.view:
                        break
                    continue
            reports[key] = reply
        if view == net.view:
            for i in range(max((len(r.get("pages", [])) for r in reports.values()), default=0)):
                page = {k: r["pages"][i] for k, r in reports.items() if i < len(r.get("pages", []))}
                for item in page.values():
                    if item["entry"]:
                        try:
                            witness.learn(item["entry"])
                        except (ValueError, KeyError, TypeError, InvalidSignature):
                            pass
                witness.discover(page)
        refresh()
        witness.current = view == net.view and len(set(reports).intersection(net.keys)) >= net.q
        if view == net.view and view not in net.bootstrap:
            witness.evaluate(reports, time.monotonic())
        elif view in net.bootstrap:
            witness.current = False
        # После подтверждённого перехода сразу проверяем связность нового
        # состава. Пока не ответило большинство, голосовать по-прежнему нельзя.
        if view == net.view:
            await asyncio.sleep(2 if net.period == 60 else 30)


async def replicate(witness, transport):
    async def pull(key):
        # Если источник пропал, любой сосед может вернуть его подписанный журнал.
        direct = [key] if key not in witness.net.retired else []
        for peer in direct + [k for k in witness.net.keys if k not in (key, witness.key)]:
            try:
                page = await transport.call(peer, dict(op="sync", source=key, after=witness.cursor(key)))
                if page:
                    # При догоняющей синхронизации граница составов может попасть в середину страницы.
                    prefix = []
                    for item in page:
                        try:
                            witness.net.ballot(item[1])
                        except ValueError:
                            break
                        prefix.append(item)
                    witness.absorb(key, prefix)
                if page or peer == key:
                    return len(page) == 12
            except Exception:
                continue
        return False
    while witness.key not in witness.net.retired:
        # Для прежних составов подлинники уже сохранены в защищённом журнале.
        keys = set(witness.net.keys) - {witness.key}
        backlog = await asyncio.gather(*(pull(k) for k in keys))
        await asyncio.sleep(2 if any(backlog) or witness.net.period == 60 else 30)


async def serve(path, net):
    witness = Witness(path, net)
    witness.current = not net.rotating
    transport = Transport(net, "fast", path)
    row = net.members[witness.key]
    check(transport.source == row["host"])
    ctx = net.context(path, True)
    peers = {decode(p["tls"]): k for k, p in net.members.items()}
    def refresh():
        for key, member in net.members.items():
            cert = decode(member["tls"])
            if cert not in peers:
                # Только дополнение доверенных сертификатов после проверки кворума.
                ctx.load_verify_locations(cadata=cert)
                transport.ctx.load_verify_locations(cadata=cert)
                peers[cert] = key

    budget, updated = 60.0, time.monotonic()
    slots = asyncio.Semaphore(12)

    async def accept(reader, writer):
        nonlocal budget, updated
        try:
            if slots.locked():
                return
            async with slots:
                identity = peers.get(writer.get_extra_info("ssl_object").getpeercert(binary_form=True))
                auth = identity is not None and identity not in net.retired
                if not auth:
                    now = time.monotonic()
                    budget = min(60.0, budget + 8*(now-updated))
                    updated = now
                    if budget < 1:
                        return
                    budget -= 1
                raw = await asyncio.wait_for(reader.readuntil(b"\n"), 6)
                request = parse(raw)
                # Вернувшемуся узлу сообщаем решение о его выводе. Приватный
                # обмен журналами и наблюдения ему больше недоступны.
                if request.get("op") in ("sync", "receipts", "controls"):
                    check(identity in net.keys or identity in witness.vetted or identity in witness.ready)
                if identity in net.retired and request.get("op") == "monitor":
                    reply = dict(move=net.steps[request["view"]])
                else:
                    reply = witness.handle(request, int(time.time()), auth)
                wire = text(reply).encode()+b"\n"
                check(len(wire) <= LIMIT)
                writer.write(wire)
                await asyncio.wait_for(writer.drain(), 5)
        except Exception:
            pass
        finally:
            writer.close()

    try:
        options = dict(ssl=ctx, ssl_handshake_timeout=6, limit=LIMIT, backlog=32)
        async with await asyncio.start_server(accept, row["host"], row["port"], **options), \
                   await asyncio.start_server(accept, "127.0.0.1", row["port"], **options):
            if net.rotating:
                await asyncio.gather(replicate(witness, transport), supervise(witness, transport, refresh))
            else:
                await replicate(witness, transport)
    finally:
        witness.close()


def service_network(config):
    # Из выпуска заимствуем проверенные адреса. Право голоса появляется лишь
    # после загрузки и сверки всех снимков в собственном журнале.
    checked = client_network(config)
    base = Network(base_config(config))
    base.bootstrap = checked.steps
    for key in checked.keys:
        if key not in base.members:
            base.remember(checked.members[key])
            base.seeds.add(key)
    return base


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("op", choices=["init", "serve", "grant", "status", "export"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--network", type=Path, default=Path(__file__).with_name("name-network.json"))
    args = parser.parse_args()
    path = args.directory.absolute()
    if args.op == "init":
        print(text(initialize(path)))
        return
    net = service_network(read_config(args.network.read_bytes()))
    if args.op == "serve":
        asyncio.run(serve(path, net))
    elif args.op == "grant":
        job = parse(sys.stdin.buffer.read(2048))
        fields(job, "owner", "device")
        grant(path, net, job["owner"], job["device"], int(time.time()))
    else:
        permissions(path)
        # Только чтение, чтобы проверка не воссоздавала потерянный индекс.
        for file in ("guard", "replica"):
            check((path/(file+".sqlite")).is_file())
        db = sqlite3.connect("file:"+str(path/"replica.sqlite")+"?mode=ro", uri=True)
        db.execute("ATTACH DATABASE ? AS secure", ("file:"+str(path/"guard.sqlite")+"?mode=ro",))
        names = db.execute("""SELECT count(*) FROM (
            SELECT name,owner FROM votes GROUP BY name,owner HAVING count(*)>=?
            UNION SELECT name,owner FROM secure.saved)""", (net.q,)).fetchone()[0]
        log = sqlite3.connect("file:"+str(path/"guard.sqlite")+"?mode=ro", uri=True)
        log.execute("BEGIN")
        _, _, raw_size, packed_size = read_archive(log, net)
        if args.op == "export":
            check(net.view not in net.bootstrap)
            print(text(net.publication()))
            log.close()
            db.close()
            return
        key = log.execute("SELECT key FROM identity").fetchone()[0]
        learned = log.execute("SELECT count(*) FROM learned").fetchone()[0]
        samples = log.execute("SELECT count(*) FROM reliability").fetchone()[0]
        ready = log.execute("SELECT count(*) FROM reserve WHERE view=?", (net.view,)).fetchone()[0]
        saved = log.execute("SELECT count(*) FROM saved").fetchone()[0]
        log_rows = log.execute("SELECT count(*) FROM changes").fetchone()[0]
        stale = log.execute("SELECT count(*) FROM reserve WHERE view<>?", (net.view,)).fetchone()[0]
        log.close()
        print(text(dict(network=net.root, confirmed=names, archived=saved, changes=len(net.steps),
                        checkpoints=len(net.checkpoints), pending=len(net.pending),
                        reserves=ready, learned=learned, observed=samples,
                        rawBytes=raw_size, archiveBytes=packed_size,
                        openRows=log_rows, obsoleteReserves=stale,
                        voting=key in net.keys, retired=key in net.retired)))
        db.close()


if __name__ == "__main__":
    main()
