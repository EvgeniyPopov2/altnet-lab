"""Обмен только подписанной публичной поставкой между явной парой узлов Yggdrasil."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import socket
import sys
import threading
import time


def transfer_deadline(started, received):
    # Socket read timeouts bound idle connections. A healthy slow download earns
    # additional time from bytes actually received, within a fixed total budget.
    return started + min(3*60*60, 60 + received/4096)


def download(route, path, destination, limit, cancelled):
    if not re.fullmatch(r"/v1/(?:catalog|[a-f0-9]{64}/(?:bundle|signature))", path):
        raise ValueError("Неизвестный ресурс каталога")
    if cancelled():
        raise InterruptedError()
    started = time.monotonic()
    with route.connection() as sock:
        sock.sendall(f"GET {path} HTTP/1.1\r\nHost: [{route.peer}]:{route.port}\r\nConnection: close\r\n\r\n".encode("ascii"))
        with http.client.HTTPResponse(sock) as response:
            response.begin()
            lengths = response.headers.get_all("Content-Length", [])
            if (response.status != 200 or response.getheader("Transfer-Encoding") or len(lengths) != 1 or
                    not re.fullmatch(r"[1-9][0-9]{0,8}", lengths[0]) or int(lengths[0]) > limit):
                raise ValueError("Сосед не передал допустимый публичный ресурс")
            remaining = int(lengths[0])
            with destination.open("xb") as out:
                while remaining:
                    if cancelled() or time.monotonic() >= transfer_deadline(started, int(lengths[0])-remaining):
                        raise InterruptedError()
                    data = response.read1(min(65536, remaining))
                    if not data:
                        raise OSError("Передача прервана")
                    out.write(data)
                    remaining -= len(data)


class CatalogMirror(ThreadingHTTPServer):
    address_family = socket.AF_INET6
    daemon_threads = True

    def __init__(self, route, sources, enabled, accepts=None):
        self.route, self.sources, self.enabled = route, sources, enabled
        self.accepts = accepts or (lambda address: address == route.peer)
        self.slots = threading.BoundedSemaphore(2)
        super().__init__((route.source, route.port), Handler, bind_and_activate=False)
        try:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            if sys.platform.startswith("linux"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, route.interface.encode("ascii")+b"\0")
            elif sys.platform == "win32":
                self.socket.setsockopt(socket.IPPROTO_IPV6, getattr(socket,"IPV6_UNICAST_IF",31), socket.if_nametoindex(route.interface))
            else:
                raise OSError("Нет привязки к интерфейсу Yggdrasil")
            self.server_bind()
            self.server_activate()
        except BaseException:
            self.server_close()
            raise

    def process_request(self, request, address):
        if not self.accepts(address[0]) or not self.enabled() or not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(8)
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request,address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        server = self.server
        if not server.enabled() or self.headers.get_all("Host") != [f"[{server.route.source}]:{server.route.port}"]:
            self.send_error(404)
            return
        resource = server.sources.mirror_file(self.path)
        if resource is None:
            self.send_error(404)
            return
        from contextlib import ExitStack
        import os
        with ExitStack() as opened:
            try:
                stream = None if isinstance(resource, bytes) else opened.enter_context(resource.open("rb"))
                size = os.fstat(stream.fileno()).st_size if stream else len(resource)
            except FileNotFoundError:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Type","application/octet-stream")
            self.end_headers()
            deadline = time.monotonic()+75
            if stream:
                while server.enabled() and server.accepts(self.client_address[0]) and time.monotonic()<deadline and (chunk:=stream.read(65536)):
                    self.wfile.write(chunk)
            else:
                self.wfile.write(resource)

