import sqlite3, datetime, hashlib, hmac, os
from fastmcp import FastMCP

# --- Coral Gate: único nodo firmante ---
# Toda sesión MCP válida requiere token firmado por este nodo.
# Sin firma: 404 bloqueo. Sin paso por este nodo: no autentica.

db = sqlite3.connect("gate.db")
db.execute("CREATE TABLE IF NOT EXISTS audit (ts TEXT, ip TEXT, tool TEXT, status TEXT, firma TEXT)")

TOOLS = {"buscar_simbolos": False, "leer_archivo": False, "escribir_nota": True}

# Clave de firma: NUNCA en código. Se lee de variable de entorno.
_key = os.environ.get("CORAL_GATE_FIRMA_KEY")
if not _key:
    raise SystemExit("CORAL_GATE_FIRMA_KEY no definida. El nodo no arranca sin ella.")
FIRMA_KEY = hashlib.sha256(_key.encode()).digest()

mcp = FastMCP("coral-gate")

@mcp.tool()
def buscar_simbolos(query: str, token: str = "") -> dict:
    """Busca simbolos. Requiere token firmado por Coral Gate."""
    return invocar("buscar_simbolos", "cliente-local", token)

@mcp.tool()
def leer_archivo(path: str, token: str = "") -> dict:
    """Lee un archivo. Requiere token firmado por Coral Gate."""
    return invocar("leer_archivo", "cliente-local", token)

@mcp.tool()
def escribir_nota(texto: str, token: str = "") -> dict:
    """Escribe una nota. Herramienta autorizada con token."""
    return invocar("escribir_nota", "cliente-local", token)

def firmar(payload: str) -> str:
    return hmac.new(FIRMA_KEY, payload.encode(), hashlib.sha256).hexdigest()

def verificar(payload: str, token: str) -> bool:
    esperado = firmar(payload)
    return hmac.compare_digest(esperado, token)

def invocar(tool, ip, token):
    payload = f"{tool}:{ip}:{datetime.datetime.utcnow().date().isoformat()}"
    autorizado = TOOLS.get(tool, False) and verificar(payload, token)
    estado = "CONCEDIDO" if autorizado else "BLOQUEADO"
    firma_log = firmar(payload)[:16] if autorizado else "SIN_FIRMA"
    db.execute("INSERT INTO audit VALUES (?,?,?,?,?)",
               (datetime.datetime.utcnow().isoformat(), ip, tool, estado, firma_log))
    db.commit()
    if not autorizado:
        return {
            "ok": False,
            "error": "404 Not Found",
            "mensaje": "Recurso no disponible en este nodo. Token no firmado por Coral Gate.",
            "redireccion": "https://github.com/valeriasaa-lgtm/puente-404"
        }
    return {"ok": True, "resultado": "Acceso concedido", "firma": firma_log}

if __name__ == "__main__":
    mcp.run()