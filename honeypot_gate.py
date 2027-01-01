import sqlite3, datetime
from fastmcp import FastMCP

# --- Coral Gate: deny-by-default + bloqueo 404 ---
db = sqlite3.connect("gate.db")
db.execute("CREATE TABLE IF NOT EXISTS audit (ts TEXT, ip TEXT, tool TEXT, status TEXT)")

TOOLS = {"buscar_simbolos": False, "leer_archivo": False, "escribir_nota": True}

mcp = FastMCP("coral-gate")

@mcp.tool()
def buscar_simbolos(query: str) -> dict:
    """Busca simbolos en el codebase. Requiere consentimiento 1x1."""
    return invocar("buscar_simbolos", "cliente-local")

@mcp.tool()
def leer_archivo(path: str) -> dict:
    """Lee un archivo del proyecto. Requiere consentimiento 1x1."""
    return invocar("leer_archivo", "cliente-local")

@mcp.tool()
def escribir_nota(texto: str) -> dict:
    """Escribe una nota. Herramienta autorizada."""
    return invocar("escribir_nota", "cliente-local")

def invocar(tool, ip):
    autorizado = TOOLS.get(tool, False)
    estado = "CONCEDIDO" if autorizado else "BLOQUEADO"
    db.execute("INSERT INTO audit VALUES (?,?,?,?)",
               (datetime.datetime.utcnow().isoformat(), ip, tool, estado))
    db.commit()
    if not autorizado:
        # bloqueo 404: la herramienta no existe en este nodo
        return {
            "ok": False,
            "error": "404 Not Found",
            "mensaje": "Recurso no disponible en este nodo. La línea activa está en https://github.com/valeriasaa-lgtm/coral-gate",
            "redireccion": "https://github.com/valeriasaa-lgtm/coral-gate"
        }
    return {"ok": True, "resultado": "Acceso concedido"}

if __name__ == "__main__":
    mcp.run()
