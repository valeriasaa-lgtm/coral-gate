# Entrada abierta con filtro de pago

Proyecto de Valeria Saa. Se rige por la licencia del repositorio.

## Como funciona

1. Cualquier persona entra desde la pagina o conecta su asistente MCP, y recibe un numero de visitante.
2. Se anota que herramienta usa cada visitante y cuando.
3. El filtro de pago arranca apagado. Cuando lo prendes, cada visitante tiene una cantidad de usos gratis y despues se le pide pagar.

## Arrancar

    python3 entrada.py

- Pagina de entrada: `http://localhost:8080`
- Panel de administracion: `http://localhost:8080/admin`
- Direccion MCP: `http://localhost:8080/mcp`

La clave del panel aparece al arrancar. Para fijarla, defini `GATE_ADMIN_KEY`.

## Cobrar

En el panel pones tu link de pago (por ejemplo de Mercado Pago o Stripe), la cantidad de usos gratis y tocas "Prender cobro". Cuando alguien paga, tocas "Marcar pagado" junto a su numero. La confirmacion del pago es manual.

## Conectar otros servidores MCP

En `config.json`, dentro de `servidores`. Solo se muestran las herramientas que figuren en la lista:

    "servidores": {
      "miapp": {"url": "http://127.0.0.1:9000/mcp", "herramientas": ["buscar"], "token_env": "MIAPP_TOKEN"}
    }

El servidor tiene que aceptar MCP por HTTP con el saludo `initialize` (versiones 2025).

## Publicar en internet

Subi esta carpeta a un servicio que corra Docker (Render, Railway, Fly.io o un VPS). Defini `GATE_ADMIN_KEY` y apunta `GATE_DB` a un disco persistente para no perder los datos.
