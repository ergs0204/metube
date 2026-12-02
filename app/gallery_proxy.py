"""Per-worker egress proxy for native download engines.

Resolve and connect in Python using the existing address policy so it also
covers Rust HTTP requests, redirects and CDN URLs. Never resolve twice.
"""

import contextlib
import select
import socket
import socketserver
import threading
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlsplit
from url_guard import _real_getaddrinfo, _address_is_global, _hostname_is_blocked


class _Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass  # Request targets can contain signed URLs or credentials.

    def _connect(self, host, port):
        if not host or (not self.server.allow_private and _hostname_is_blocked(host)):
            raise OSError('Blocked host')
        addresses = _real_getaddrinfo(host, port, type=socket.SOCK_STREAM)
        for family, kind, proto, _, address in addresses:
            if not self.server.allow_private and not _address_is_global(address[0]):
                continue
            connection = socket.socket(family, kind, proto)
            connection.settimeout(30)
            try:
                connection.connect(address)
                return connection
            except OSError:
                connection.close()
        raise OSError('No permitted upstream address')

    def _relay(self, upstream):
        sockets = [self.connection, upstream]
        while True:
            readable, _, _ = select.select(sockets, [], [], 60)
            if not readable:
                return
            for source in readable:
                data = source.recv(65536)
                if not data:
                    return
                (upstream if source is self.connection else self.connection).sendall(data)

    def do_CONNECT(self):
        try:
            target = urlsplit('//' + self.path)
            with self._connect(target.hostname, target.port or 443) as upstream:
                self.send_response(200)
                self.end_headers()
                self._relay(upstream)
        except (OSError, ValueError):
            self.close_connection = True

    def do_GET(self):
        try:
            target = urlsplit(self.path)
            if target.scheme != 'http' or not target.hostname or target.username:
                self.send_error(400)
                return
            with self._connect(target.hostname, target.port or 80) as upstream:
                path = target.path or '/'
                if target.query:
                    path += '?' + target.query
                headers = ''.join(
                    f'{key}: {value}\r\n' for key, value in self.headers.items()
                    if key.lower() not in ('proxy-connection', 'proxy-authorization', 'connection')
                )
                upstream.sendall(f'GET {path} HTTP/1.1\r\n{headers}Connection: close\r\n\r\n'.encode('latin-1'))
                while data := upstream.recv(65536):
                    self.connection.sendall(data)
                self.close_connection = True
        except (OSError, ValueError):
            self.close_connection = True


class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True


@contextlib.contextmanager
def guarded_proxy(allow_private=False):
    # Socket creation/bind does not resolve any destination. Only the Rust child
    # connects to this listener; _connect judges every upstream dial, without
    # inheriting yt-dlp's exceptions for configured helper-service endpoints.
    with _Server(('127.0.0.1', 0), _Handler) as server:
        server.allow_private = allow_private
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_address[1]}'
        finally:
            server.shutdown()
            thread.join()
