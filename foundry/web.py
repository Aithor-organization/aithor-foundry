"""Development UI, loopback only. Not an installed desktop app or OS sandbox."""
import argparse
import json
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from .product import Foundry
from .safety import Blocked, canonical, json_bytes

def handler(store, port, qa=False):
    nonce=secrets.token_urlsafe(32)  # ephemeral CSRF nonce; no account/identity auth
    origin='http://127.0.0.1:'+str(port)
    class Handler(BaseHTTPRequestHandler):
        timeout=5  # one connection at a time: a client that stops sending must not hold the others
        def log_message(self,*args):pass
        def send(self,code,data,mime='application/json'):
            self.send_response(code);self.send_header('Content-Type',mime+'; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'nonce-"+nonce+"'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers();self.wfile.write(data)
        def do_GET(self):
            if self.headers.get('Host')!='127.0.0.1:'+str(port):return self.send(403,b'{}')
            if self.path!='/':return self.send(404,b'{}')
            data=(Path(__file__).parent/'ui.html').read_text(encoding='utf-8').replace('__NONCE__',nonce).replace('__QA__','true' if qa else 'false')
            self.send(200,data.encode('utf-8'),'text/html')
        def do_POST(self):
            try:length=int(self.headers.get('Content-Length','0'))
            except ValueError:length=-1
            # Read the bounded body before any refusal: closing with unread bytes resets the client before it sees the answer.
            body=self.rfile.read(length) if 0<length<=16000 else b''
            if (self.headers.get('Host')!='127.0.0.1:'+str(port) or self.headers.get('Origin')!=origin
                or self.headers.get('X-Foundry-Nonce')!=nonce or self.headers.get('Content-Type')!='application/json'):
                return self.send(403,canonical({'error':'same-origin review required'}))
            try:
                if not 0<length<=16000:raise Blocked('request budget')
                data=json_bytes(body)
                if not isinstance(data,dict):raise Blocked('request object required')
                f=Foundry(store)
                try:
                    action=self.path.removeprefix('/api/')
                    if action=='import':result=f.ingest(data['source'])
                    elif action=='approve':result=f.approve(data['plan'],data['hash'],data['confirmation'],actor='local_ui',simulation=qa)
                    elif action=='apply':result=f.apply(data['plan'])
                    elif action=='export':result=f.export(data['job'],data['destination'])
                    elif action in ('analyze','propose','verify','rollback'):result=getattr(f,action)(data['job'])
                    else:raise Blocked('unknown action')
                finally:f.close()
                self.send(200,canonical(result))
            except (Blocked,OSError,ValueError,KeyError) as exc:
                self.send(409,canonical({'error':str(exc)}))
    return Handler

def main():
    p=argparse.ArgumentParser();p.add_argument('--store',default='.foundry-ui-store');p.add_argument('--port',type=int,default=8765)
    p.add_argument('--qa',action='store_true',help='mark all confirmations as QA simulations')
    a=p.parse_args();server=HTTPServer(('127.0.0.1',a.port),handler(Path(a.store),a.port,a.qa))
    print('Foundry development UI: http://127.0.0.1:'+str(a.port),flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()

if __name__=='__main__':main()
