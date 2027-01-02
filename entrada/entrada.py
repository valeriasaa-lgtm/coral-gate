#!/usr/bin/env python3
"""Gate de entrada - proyecto de Valeria Saa (github.com/valeriasaa-lgtm).

1. Entra cualquiera y recibe un numero de visitante.
2. Cada uso de una herramienta queda anotado.
3. El filtro de pago viene apagado. Se prende desde /admin.
Solo usa Python estandar (3.9+).
"""
import hashlib, hmac, html, json, os, secrets, sqlite3, threading, time
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("GATE_DB", os.path.join(BASE, "entrada.db"))
PORT = int(os.environ.get("PORT", "8080"))
HOST = os.environ.get("GATE_HOST", "0.0.0.0")
LOCK = threading.RLock()
VERSIONES = ["2025-11-25", "2025-06-18", "2025-03-26"]

with open(os.path.join(BASE, "config.json"), encoding="utf-8") as f:
    CFG = json.load(f)

db = sqlite3.connect(DB, check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS visitantes(id INTEGER PRIMARY KEY, clave TEXT UNIQUE, nombre TEXT,
  alta TEXT, pagado INTEGER DEFAULT 0, bloqueado INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS usos(id INTEGER PRIMARY KEY, fecha TEXT, visitante INTEGER, herramienta TEXT, estado TEXT);
CREATE TABLE IF NOT EXISTS notas(id INTEGER PRIMARY KEY, fecha TEXT, visitante INTEGER, texto TEXT);
CREATE TABLE IF NOT EXISTS ajustes(k TEXT PRIMARY KEY, v TEXT);
""")


def q(sql, *a):
    with LOCK:
        cur = db.execute(sql, a)
        rows = cur.fetchall()
        db.commit()
        return rows


def ahora():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def h(s):
    return hashlib.sha256(s.encode()).hexdigest()


def ajuste(k):
    r = q("SELECT v FROM ajustes WHERE k=?", k)
    return json.loads(r[0]["v"]) if r else CFG[k]


def guardar(k, v):
    q("INSERT OR REPLACE INTO ajustes VALUES(?,?)", k, json.dumps(v))


ADMIN = os.environ.get("GATE_ADMIN_KEY") or secrets.token_urlsafe(18)


def nuevo(nombre):
    clave = secrets.token_urlsafe(18)
    q("INSERT INTO visitantes(clave,nombre,alta) VALUES(?,?,?)", h(clave), (nombre or "anonimo")[:80], ahora())
    return clave, visitante(clave)


def visitante(clave):
    r = q("SELECT * FROM visitantes WHERE clave=?", h(clave)) if clave else []
    return r[0] if r else None


def usados(vid):
    return q("SELECT COUNT(*) n FROM usos WHERE visitante=? AND estado='ok' AND herramienta NOT IN ('bienvenida','mi_uso')", vid)[0]["n"]


# ---------- servidores MCP conectados detras de la puerta ----------
class Remoto:
    def __init__(self, nombre, cfg):
        self.nombre, self.url = nombre, cfg["url"]
        self.permitidas = set(cfg.get("herramientas", []))  # solo pasa lo que esta en la lista
        self.headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        tok = os.environ.get(cfg.get("token_env", ""), "")
        if tok:
            self.headers["Authorization"] = "Bearer " + tok
        self.n, self.listo, self.lock = 0, False, threading.Lock()

    def rpc(self, metodo, params=None, aviso=False):
        msg = {"jsonrpc": "2.0", "method": metodo, "params": params or {}}
        if not aviso:
            self.n += 1
            msg["id"] = self.n
        with urlopen(Request(self.url, json.dumps(msg).encode(), self.headers), timeout=60) as r:
            sid = r.headers.get("Mcp-Session-Id")
            if sid:
                self.headers["Mcp-Session-Id"] = sid
            if aviso:
                return None
            if "event-stream" in r.headers.get("Content-Type", ""):
                for linea in r:
                    linea = linea.decode().strip()
                    if linea.startswith("data:"):
                        d = json.loads(linea[5:])
                        if d.get("id") == msg["id"]:
                            break
                else:
                    raise RuntimeError("sin respuesta")
            else:
                d = json.loads(r.read())
        if "error" in d:
            raise RuntimeError(d["error"].get("message", "error"))
        return d["result"]

    def llamar(self, metodo, params=None):
        with self.lock:
            try:
                if not self.listo:
                    self.headers.pop("Mcp-Session-Id", None)
                    self.headers.pop("MCP-Protocol-Version", None)
                    r = self.rpc("initialize", {"protocolVersion": VERSIONES[1], "capabilities": {},
                                                "clientInfo": {"name": "gate-entrada", "version": "1.0"}})
                    self.headers["MCP-Protocol-Version"] = r["protocolVersion"]
                    self.rpc("notifications/initialized", aviso=True)
                    self.listo = True
                return self.rpc(metodo, params)
            except Exception:
                self.listo = False
                raise


REMOTOS = [Remoto(n, c) for n, c in CFG.get("servidores", {}).items()]
_cache = {"t": 0, "tools": {}}


def remotas():
    if time.time() - _cache["t"] > 60:
        tools = {}
        for s in REMOTOS:
            try:
                for t in s.llamar("tools/list")["tools"]:
                    if t["name"] in s.permitidas:
                        nombre = s.nombre + "_" + t["name"]
                        tools[nombre] = (s, t["name"], dict(t, name=nombre))
            except Exception as e:
                print("Servidor no disponible:", s.nombre, e)
        _cache.update(t=time.time(), tools=tools)
    return _cache["tools"]


# ---------- herramientas propias ----------
def t_bienvenida(v, a):
    return "Hola %s. Sos el visitante numero %d. %s" % (v["nombre"], v["id"], CFG["aviso"])


def t_mi_uso(v, a):
    return json.dumps({"visitante": v["id"], "usos": usados(v["id"]), "pagado": bool(v["pagado"]),
                       "cobro_activo": ajuste("cobro_activo"), "usos_gratis": ajuste("usos_gratis")})


def t_nota(v, a):
    texto = str(a.get("texto", "")).strip()[:2000]
    if not texto:
        raise ValueError("Falta el texto.")
    q("INSERT INTO notas(fecha,visitante,texto) VALUES(?,?,?)", ahora(), v["id"], texto)
    return "Nota guardada."


def t_mis_notas(v, a):
    r = q("SELECT fecha,texto FROM notas WHERE visitante=? ORDER BY id DESC LIMIT 50", v["id"])
    return json.dumps([dict(x) for x in r], ensure_ascii=False)


def esquema(**props):
    return {"type": "object", "properties": {k: {"type": "string", "description": d} for k, d in props.items()},
            "required": list(props)}


PROPIAS = {
    "bienvenida": (t_bienvenida, "Da la bienvenida y tu numero de visitante.", esquema()),
    "mi_uso": (t_mi_uso, "Muestra cuantos usos llevas y el estado de tu cuenta.", esquema()),
    "escribir_nota": (t_nota, "Guarda una nota en tu cuenta.", esquema(texto="Texto de la nota")),
    "mis_notas": (t_mis_notas, "Lista tus notas.", esquema()),
}


def catalogo():
    lista = [{"name": n, "description": d, "inputSchema": s} for n, (_, d, s) in PROPIAS.items()]
    return lista + [t for _, _, t in remotas().values()]


# ---------- EL FILTRO ----------
def filtro(v, herramienta):
    """Devuelve None si pasa, o el motivo si no pasa."""
    if v["bloqueado"]:
        return "Tu acceso esta suspendido."
    if herramienta in ("bienvenida", "mi_uso"):
        return None
    if ajuste("cobro_activo") and not v["pagado"] and usados(v["id"]) >= ajuste("usos_gratis"):
        link = ajuste("link_pago") or "Pedile el link de pago a la administradora."
        return "Se terminaron tus usos gratis. Para seguir, abona tu plan: %s (visitante %d)" % (link, v["id"])
    return None


def texto(s, error=False):
    return {"content": [{"type": "text", "text": s}], "isError": error}


def usar(v, nombre, args):
    nombre = str(nombre)[:120]
    rem = remotas() if nombre not in PROPIAS else {}
    if nombre not in PROPIAS and nombre not in rem:
        return texto("Esa herramienta no existe.", True)
    with LOCK:
        motivo = filtro(v, nombre)
        q("INSERT INTO usos(fecha,visitante,herramienta,estado) VALUES(?,?,?,?)", ahora(), v["id"], nombre,
          "frenado" if motivo else "ok")
        uid = q("SELECT MAX(id) i FROM usos")[0]["i"]
    if motivo:
        return texto(motivo, True)
    try:
        if nombre in PROPIAS:
            res = texto(PROPIAS[nombre][0](v, args))
        else:
            s, real, _ = rem[nombre]
            res = s.llamar("tools/call", {"name": real, "arguments": args})
    except Exception as e:
        res = texto("No se pudo completar: %s" % e, True)
    if res.get("isError"):
        q("UPDATE usos SET estado='error' WHERE id=?", uid)
    return res


# ---------- paginas ----------
CSS = """body{font-family:system-ui,sans-serif;background:#140d16;color:#f6e9f1;max-width:720px;margin:auto;padding:24px}
h1{color:#ff6fb5}input,button{font:inherit;padding:12px;border-radius:10px;border:0;margin:4px 0}
input{width:100%;box-sizing:border-box;background:#2a1d2d;color:#fff}button{background:#ff6fb5;color:#140d16;font-weight:700;cursor:pointer}
.caja{background:#211626;border-radius:14px;padding:16px;margin:14px 0;overflow-x:auto}code{word-break:break-all;color:#ffb3d9}
table{border-collapse:collapse;width:100%;font-size:14px}td,th{padding:6px;border-bottom:1px solid #3a2a3f;text-align:left}form.i{display:inline}"""
e = html.escape


def pagina(cuerpo):
    return ("<!doctype html><html lang=es><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>%s</title><style>%s</style><h1>%s</h1>%s</html>" % (e(CFG["nombre"]), CSS, e(CFG["nombre"]), cuerpo))


def form(accion, campos, boton, clase=""):
    return "<form method=post action='%s' class='%s'>%s<button>%s</button></form>" % (accion, clase, campos, boton)


def oculto(k, v):
    return "<input type=hidden name='%s' value='%s'>" % (k, e(str(v)))


def inicio():
    return pagina("<div class=caja><p>La entrada esta abierta para todos.</p><p>%s</p>%s</div>" % (
        e(CFG["aviso"]), form("/entrar", "<input name=nombre maxlength=80 placeholder='Tu nombre o apodo' required>", "Entrar")))


def adentro(clave, v, host, salida=""):
    url = ("http://" if host.startswith(("localhost", "127.")) else "https://") + host + "/mcp/" + clave
    botones = form("/probar", oculto("clave", clave) + oculto("t", "bienvenida"), "Probar bienvenida", "i") + " "
    botones += form("/probar", oculto("clave", clave) + oculto("t", "mi_uso"), "Ver mi uso", "i")
    botones += form("/probar", oculto("clave", clave) + oculto("t", "escribir_nota") +
                    "<input name=texto placeholder='Escribi una nota' required>", "Guardar nota")
    botones += form("/probar", oculto("clave", clave) + oculto("t", "mis_notas"), "Ver mis notas")
    res = "<div class=caja><code>%s</code></div>" % e(salida) if salida else ""
    return pagina("<p>Ya estas adentro, %s. Sos el visitante <b>%d</b>.</p>%s<div class=caja>%s</div>"
                  "<div class=caja>Tu direccion personal para conectar un asistente MCP (guardala, no se vuelve a mostrar):"
                  "<br><code>%s</code></div>" % (e(v["nombre"]), v["id"], res, botones, e(url)))


def login():
    return pagina("<div class=caja><h2>Panel</h2>%s</div>" % form(
        "/admin", "<input type=password name=k placeholder='Clave de administradora' required>", "Abrir panel"))


def panel():
    k = oculto("k", ADMIN)
    on = ajuste("cobro_activo")
    c = "<div class=caja><h2>Filtro de pago: %s</h2>%s" % ("PRENDIDO" if on else "APAGADO", form(
        "/admin", k + oculto("a", "cobro") + oculto("v", "0" if on else "1"), "Apagar cobro" if on else "Prender cobro"))
    c += form("/admin", k + oculto("a", "plan") + "Usos gratis por persona<input type=number min=0 name=gratis value='%d'>"
              "Link de pago<input name=link value='%s' placeholder='https://...'>" % (ajuste("usos_gratis"), e(ajuste("link_pago"))),
              "Guardar") + "</div>"
    filas = ""
    for v in q("SELECT * FROM visitantes ORDER BY id DESC LIMIT 200"):
        base = k + oculto("id", v["id"])
        b1 = form("/admin", base + oculto("a", "pagado"), "Quitar pago" if v["pagado"] else "Marcar pagado", "i")
        b2 = form("/admin", base + oculto("a", "bloqueado"), "Habilitar" if v["bloqueado"] else "Suspender", "i")
        filas += "<tr><td>%d</td><td>%s</td><td>%s</td><td>%d</td><td>%s %s</td></tr>" % (
            v["id"], e(v["nombre"]), v["alta"], usados(v["id"]), b1, b2)
    c += "<div class=caja><h2>Visitantes</h2><table><tr><th>#</th><th>Nombre</th><th>Entro (UTC)</th><th>Usos</th><th></th></tr>%s</table></div>" % filas
    usos = "".join("<tr><td>%s</td><td>%d</td><td>%s</td><td>%s</td></tr>" % (u["fecha"], u["visitante"], e(u["herramienta"]), u["estado"])
                   for u in q("SELECT * FROM usos ORDER BY id DESC LIMIT 50"))
    c += "<div class=caja><h2>Ultimos usos</h2><table>%s</table></div>" % usos
    return pagina(c)


_ritmo = {}


def demasiados(ip):
    m = int(time.time() // 60)
    with LOCK:
        if len(_ritmo) > 10000:
            _ritmo.clear()
        _ritmo[(ip, m)] = _ritmo.get((ip, m), 0) + 1
        return _ritmo[(ip, m)] > CFG.get("limite_por_minuto", 120)


class H(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, *a):
        pass  # no imprimir direcciones con claves

    def out(self, code, body="", tipo="application/json", extra=None):
        if not isinstance(body, str):
            body = json.dumps(body, ensure_ascii=False)
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", tipo + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(b)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def web(self, s, code=200):
        self.out(code, s, "text/html")

    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/":
            self.web(inicio())
        elif p == "/admin":
            self.web(login())
        elif p == "/health":
            self.out(200, {"ok": True, "cobro_activo": ajuste("cobro_activo")})
        elif p.startswith("/mcp"):
            self.out(405, {"error": "usa POST"}, extra={"Allow": "POST"})
        else:
            self.out(404, {"error": "no encontrado"})

    def do_DELETE(self):
        self.out(200, {})

    def do_POST(self):
        if demasiados(self.client_address[0]):
            return self.out(429, {"error": "demasiados pedidos, espera un minuto"})
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = -1
        if n < 0 or n > 1000000:
            return self.out(413, {"error": "pedido demasiado grande"})
        raw = self.rfile.read(n)
        p = urlparse(self.path).path
        host = self.headers.get("Host", "localhost")
        if p == "/mcp" or p.startswith("/mcp/"):
            return self.mcp(p, raw)
        f = {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace")).items()}
        if p == "/entrar":
            clave, v = nuevo(f.get("nombre", "").strip())
            return self.web(adentro(clave, v, host))
        if p == "/probar":
            v = visitante(f.get("clave"))
            if not v or f.get("t") not in PROPIAS:
                return self.web(inicio(), 403)
            r = usar(v, f["t"], {"texto": f.get("texto", "")})
            return self.web(adentro(f["clave"], v, host, r["content"][0]["text"]))
        if p == "/admin":
            if not hmac.compare_digest(f.get("k", "").encode(), ADMIN.encode()):
                return self.web(login(), 403)
            a = f.get("a")
            if a == "cobro":
                guardar("cobro_activo", f.get("v") == "1")
            elif a == "plan":
                g = f.get("gratis", "0")
                guardar("usos_gratis", int(g) if g.isdigit() else 0)
                link = f.get("link", "").strip()[:300]
                guardar("link_pago", link if link.startswith("https://") else "")
            elif a in ("pagado", "bloqueado") and f.get("id", "").isdigit():
                q("UPDATE visitantes SET %s=1-%s WHERE id=?" % (a, a), int(f["id"]))
            return self.web(panel())
        self.out(404, {"error": "no encontrado"})

    def mcp(self, p, raw):
        try:
            m = json.loads(raw)
            assert isinstance(m, dict)
        except Exception:
            return self.out(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "JSON invalido"}})
        mid, metodo, par = m.get("id"), m.get("method"), m.get("params") or {}
        if not isinstance(par, dict):
            par = {}

        def ok(r, extra=None):
            self.out(200, {"jsonrpc": "2.0", "id": mid, "result": r}, extra=extra)

        def err(c, s):
            self.out(200, {"jsonrpc": "2.0", "id": mid, "error": {"code": c, "message": s}})

        if mid is None:
            return self.out(202, "")
        auth = self.headers.get("Authorization", "")
        clave = p[5:] if p.startswith("/mcp/") else (auth[7:] if auth.startswith("Bearer ") else "")
        fija = bool(clave)
        v = visitante(clave or self.headers.get("Mcp-Session-Id", ""))
        if fija and not v:
            return self.out(401, {"error": "clave invalida"})
        if metodo == "initialize":
            extra = {}
            if not v:
                info = par.get("clientInfo") if isinstance(par.get("clientInfo"), dict) else {}
                sid, v = nuevo("MCP: " + str(info.get("name", "cliente")))
                extra["Mcp-Session-Id"] = sid
            ver = par.get("protocolVersion")
            return ok({"protocolVersion": ver if ver in VERSIONES else VERSIONES[0],
                       "capabilities": {"tools": {}},
                       "serverInfo": {"name": CFG["nombre"], "version": "1.0.0"},
                       "instructions": CFG["aviso"]}, extra)
        if metodo == "ping":
            return ok({})
        if metodo not in ("tools/list", "tools/call"):
            return err(-32601, "Metodo no disponible")
        if not v:
            return self.out(404, {"error": "sesion desconocida, volve a conectar"})
        if metodo == "tools/list":
            return ok({"tools": catalogo()})
        args = par.get("arguments") if isinstance(par.get("arguments"), dict) else {}
        ok(usar(v, par.get("name"), args))


if __name__ == "__main__":
    print("%s funcionando en el puerto %d" % (CFG["nombre"], PORT), flush=True)
    if not os.environ.get("GATE_ADMIN_KEY"):
        print("Clave temporal del panel /admin:", ADMIN, flush=True)
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
