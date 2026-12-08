"""The local review server reads a bounded body before it refuses, and drops a client that stops sending."""
import io
import socket
import tempfile
import threading
import unittest
from http.server import HTTPServer
from foundry.web import handler


class BodyTests(unittest.TestCase):
    def refuse(self, length, rfile):
        handled = object.__new__(handler('unused', 0)); handled.headers = {'Content-Length': length}; handled.rfile = rfile; sent = []
        handled.send = lambda code, data, mime='': sent.append((code, rfile.tell() if rfile else None))
        handled.do_POST(); return sent

    def test_a_refusal_reads_the_body_first(self):
        for size in (1, 2, 16000):
            with self.subTest(size): self.assertEqual(self.refuse(str(size), io.BytesIO(b'x' * (size + 5))), [(403, size)])

    def test_a_body_outside_the_budget_is_not_read(self):
        for length in ('0', '-1', '16001', 'x', ''):
            with self.subTest(length): self.assertEqual(self.refuse(length, io.BytesIO(b'x' * 20000)), [(403, 0)])

    def test_a_client_that_stops_sending_is_dropped(self):
        with tempfile.TemporaryDirectory() as temp:
            server = HTTPServer(('127.0.0.1', 0), handler(temp, 0)); self.assertEqual(server.RequestHandlerClass.timeout, 5)
            server.RequestHandlerClass.timeout = 0.3
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            try:
                with socket.create_connection(('127.0.0.1', server.server_port)) as stuck:
                    stuck.sendall(b'POST / HTTP/1.1\r\nContent-Length: 16000\r\n\r\n')
                    with socket.create_connection(('127.0.0.1', server.server_port), timeout=5) as other:
                        other.sendall(b'POST / HTTP/1.1\r\nContent-Length: 1\r\n\r\nx')
                        self.assertIn(b'403', other.recv(100))
            finally:
                server.shutdown(); server.server_close(); thread.join()


if __name__ == '__main__':
    unittest.main()
