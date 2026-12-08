import http.client
import tempfile
import threading
import unittest
from http.server import HTTPServer
from foundry.web import handler

class LocalBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.server=HTTPServer(('127.0.0.1',0),handler(self.temp.name,0))
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
    def tearDown(self):self.server.shutdown();self.server.server_close();self.thread.join();self.temp.cleanup()
    def test_dns_rebind_host_denied(self):
        c=http.client.HTTPConnection('127.0.0.1',self.server.server_port)
        c.request('GET','/',headers={'Host':'evil.invalid'});r=c.getresponse();self.assertEqual(r.status,403);r.read();c.close()
    def test_missing_origin_and_nonce_denied(self):
        c=http.client.HTTPConnection('127.0.0.1',self.server.server_port)
        c.request('POST','/api/import',body='{}',headers={'Host':'127.0.0.1:0','Content-Type':'application/json'})
        r=c.getresponse();self.assertEqual(r.status,403);r.read();c.close()
