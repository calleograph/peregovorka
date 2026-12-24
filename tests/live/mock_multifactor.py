"""Подставная MULTIFACTOR для живых сценариев: API (/ping, /.well-known/jwks.json, /access/requests) и страница подтверждения на одном адресе https://localhost:PORT.
Возврат — как у настоящей: форма POST с accessToken на адрес сервера. Настоящую службу, её приложение и доставку уведомлений НЕ проверяет.
Запуск: python mock_multifactor.py PORT КАТАЛОГ  (в каталоге появится cert.pem — его передают стенду в LDAP_CA_FILE). Ключи ресурса: rs_stand / stand-secret."""
import base64, datetime, html, ipaddress, json, os, ssl, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID

KEY, SECRET = "rs_stand", "stand-secret"
PORT, DIR = int(sys.argv[1]), sys.argv[2]
SIGN = rsa.generate_private_key(public_exponent=65537, key_size=2048)
reqs = {}


def b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def certificate():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(now - datetime.timedelta(hours=1)).not_valid_after(now + datetime.timedelta(days=2))
         .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
         .add_extension(x509.BasicConstraints(True, None), True).sign(k, hashes.SHA256()))
    cert, key = os.path.join(DIR, "cert.pem"), os.path.join(DIR, "key.pem")
    open(key, "wb").write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    open(cert, "wb").write(c.public_bytes(serialization.Encoding.PEM))
    return cert, key


def token(rid):
    now = int(time.time())
    msg = b64(json.dumps({"typ": "JWT", "alg": "RS256", "kid": "stand"}).encode()) + "." + b64(json.dumps(
        {"iss": f"https://localhost:{PORT}", "aud": KEY, "sub": reqs[rid]["identity"], "jti": rid, "iat": now, "exp": now + 300}).encode())
    return msg + "." + b64(SIGN.sign(msg.encode(), padding.PKCS1v15(), hashes.SHA256()))


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        rid = self.path.strip("/")
        if self.path == "/ping":
            return self.send(200, {"model": "Pong", "success": True})
        if self.path == "/.well-known/jwks.json":
            n = SIGN.public_key().public_numbers()
            return self.send(200, {"keys": [{"kty": "RSA", "alg": "RS256", "kid": "stand", "e": b64(n.e.to_bytes(3, "big")), "n": b64(n.n.to_bytes(256, "big"))}]})
        if rid not in reqs:
            return self.send(404, "нет такого запроса", "text/plain")
        r = reqs[rid]
        self.send(200, f"<!doctype html><title>Подставная служба подтверждения</title><h1>Подтвердите вход: {html.escape(r['identity'])}</h1>"
                       f"<form method=post action=\"{html.escape(r['callback']['action'])}\"><input type=hidden name=accessToken value=\"{token(rid)}\"><button id=ok>Подтвердить</button></form>", "text/html")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path != "/access/requests" or self.headers.get("Authorization") != "Basic " + base64.b64encode(f"{KEY}:{SECRET}".encode()).decode():
            self.send_response(401); self.send_header("Content-Length", "0"); self.end_headers()
            return
        if not body.get("identity"):
            return self.send(400, {"success": False, "message": "identity"})
        rid = "St" + base64.b32encode(os.urandom(5)).decode()
        reqs[rid] = body
        self.send(200, {"success": True, "model": {"id": rid, "url": f"https://localhost:{PORT}/{rid}"}})


srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain(*certificate())
srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
print("готово", flush=True)
srv.serve_forever()
