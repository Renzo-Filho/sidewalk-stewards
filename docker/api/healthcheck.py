"""Health check of the api container: GET /api/health over the API's Unix socket."""
import http.client
import socket
import sys

SOCKET = "/run/stewards/api.sock"


class UnixConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(SOCKET)


conn = UnixConnection("localhost", timeout=5)
conn.request("GET", "/api/health")
sys.exit(0 if conn.getresponse().status == 200 else 1)
