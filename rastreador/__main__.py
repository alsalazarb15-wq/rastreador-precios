"""Uso:
  python -m rastreador matriz [--solo exito,d1]       -> lista JSON de tiendas activas
  python -m rastreador tienda <id> [--datos datos]    -> rastrea una tienda
  python -m rastreador publicar --sitio sitio         -> tablero + correo
  python -m rastreador probar <url>                   -> muestra qué precio se lee de una página
  python -m rastreador correo-prueba                  -> envía un correo de prueba
  python -m rastreador comunidades --sitio sitio      -> lee PROMOCAJITA, Ofertu… y avisa
"""

import argparse
import json
import logging
import sys
import time
from pathlib import Path

import yaml

from .adaptadores import ADAPTADORES
from .almacen import Almacen
from .red import Cliente

RAIZ = Path(__file__).resolve().parent.parent
log = logging.getLogger("rastreador")


def cargar_config(ruta=None):
    with open(ruta or RAIZ / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def tienda_cfg(cfg, tid):
    for t in cfg.get("tiendas") or []:
        if t["id"] == tid:
            return t
    raise SystemExit(f"La tienda '{tid}' no está en config.yaml")


def cmd_matriz(cfg, a):
    activas = [t["id"] for t in cfg.get("tiendas") or [] if t.get("activa", True)]
    if a.solo and a.solo.strip():
        pedidas = [x.strip() for x in a.solo.split(",") if x.strip()]
        activas = [t for t in pedidas if any(x["id"] == t for x in cfg["tiendas"])]
    print(json.dumps(activas))


def cmd_tienda(cfg, a):
    t = tienda_cfg(cfg, a.id)
    g = cfg.get("general") or {}
    hilos = int(t.get("hilos", g.get("hilos", 4)))
    cliente = Cliente(intervalo=t.get("intervalo_segundos", g.get("intervalo_segundos", 0.35)), hilos=hilos)
    Path(a.datos).mkdir(parents=True, exist_ok=True)
    almacen = Almacen(Path(a.datos) / f"{t['id']}.db")
    minutos = float(t.get("minutos_por_tienda", g.get("minutos_por_tienda", 150)))
    inicio = time.monotonic()
    limite = inicio + minutos * 60
    clase = ADAPTADORES[t["tipo"]]
    kwargs = {}
    if t["tipo"] == "mercadolibre":
        t = dict(t, _archivo_token=str(Path(a.datos) / "_ml_token.enc"))
    if t["tipo"] == "sitemap":
        kwargs["urls_vigiladas"] = [v["url"] for v in cfg.get("vigilados") or [] if v.get("url")]
    adaptador = clase(t, cliente, almacen, limite, hilos=hilos, **kwargs)
    nota, ok = "", True
    try:
        for p in adaptador.recorrer():
            almacen.registrar(p)
    except Exception as e:
        log.exception("%s: error", t["id"])
        nota, ok = f"Error: {e}", False
    c = almacen.contadores
    completo = ok and getattr(adaptador, "completo", True)
    if not nota and not completo:
        nota = "Recorrido parcial (tiempo agotado o páginas que fallaron)"
    if cliente.fallos:
        nota = (nota + f" · {cliente.fallos} peticiones fallidas").strip(" ·")
    almacen.cerrar(time.monotonic() - inicio, completo, nota)
    log.info("%s: %d vistos, %d nuevos, %d bajas, %d subidas, %d peticiones, %.0f s",
             t["id"], c["vistos"], c["nuevos"], c["bajas"], c["subidas"], cliente.peticiones,
             time.monotonic() - inicio)
    if not ok and c["vistos"] == 0:
        sys.exit(1)


def cmd_publicar(cfg, a):
    from .publicar import publicar
    res = publicar(a.sitio, cfg, plantilla=RAIZ / "docs" / "index.html", enviar=not a.sin_correo)
    if a.vista_previa and res.get("html"):
        Path(a.vista_previa).write_text(res["html"], "utf-8")
        log.info("Vista previa del correo en %s", a.vista_previa)


def cmd_comunidades(cfg, a):
    from . import alertas
    from .comunidades import Comunidades, correo_html
    from .publicar import url_tablero
    cc = cfg.get("comunidades") or {}
    canales = [c for c in cc.get("canales") or [] if c.get("activa", True)]
    if not canales:
        log.info("No hay comunidades configuradas")
        return
    Path(a.sitio, "bd").mkdir(parents=True, exist_ok=True)
    com = Comunidades(Path(a.sitio) / "bd" / "_comunidades.db.gz", Cliente(intervalo=1.0, hilos=1))
    for c in canales:
        try:
            com.leer_canal(c.get("nombre", c["canal"]), c["canal"])
        except Exception as e:
            log.error("%s: %s", c["canal"], e)
    coinciden, todas = com.pendientes(cfg.get("vigilados") or [], cc.get("palabras") or [])
    log.info("Comunidades: %d publicaciones nuevas, %d coinciden con lo que vigilas",
             len(todas), len(coinciden))
    enviado = True
    if coinciden and not a.sin_correo:
        try:
            primero = coinciden[0]["titulo"][:60]
            asunto = (f"📣 {primero}" if len(coinciden) == 1
                      else f"📣 {len(coinciden)} ofertas de comunidades para ti")
            alertas.enviar(asunto, correo_html(coinciden, url_tablero(cfg)))
        except Exception as e:
            log.error("No se pudo enviar el correo: %s", e)
            enviado = False
    if enviado:
        com.marcar_avisadas(todas)
    com.cerrar()


def cmd_probar(cfg, a):
    from .extraer import extraer_producto
    cliente = Cliente(intervalo=0, reintentos=1)
    r = cliente.get(a.url)
    if r is None:
        print("Sin conexión con la tienda.")
        sys.exit(1)
    print(f"HTTP {r.status_code} · servidor: {r.headers.get('server', '?')} · "
          f"tipo: {r.headers.get('content-type', '?')} · {len(r.content)} bytes")
    if r.status_code >= 400:
        print(r.text[:600])
        sys.exit(1)
    datos = extraer_producto(r.text, a.url)
    print(json.dumps(datos, ensure_ascii=False, indent=2) if datos else r.text[:600])


def cmd_ml_autorizar(cfg, a):
    from .mlauth import autorizar
    from .publicar import url_base
    redirect = a.redirect or (url_base(cfg) + "ml.html")
    Path(a.datos).mkdir(parents=True, exist_ok=True)
    t = autorizar(a.codigo, redirect, Path(a.datos) / "_ml_token.enc")
    log.info("Mercado Libre autorizado (usuario %s). Token guardado cifrado.", t.get("user_id"))


def cmd_correo_prueba(cfg, a):
    from . import alertas
    ok = alertas.enviar("✅ Prueba del rastreador de precios",
                        "<p>Si lees esto, el correo del rastreador quedó bien configurado.</p>")
    sys.exit(0 if ok else 1)


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        datefmt="%H:%M:%S")
    ap = argparse.ArgumentParser(prog="rastreador")
    ap.add_argument("--config", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("matriz"); m.add_argument("--solo", default="")
    t = sub.add_parser("tienda"); t.add_argument("id"); t.add_argument("--datos", default="datos")
    p = sub.add_parser("publicar"); p.add_argument("--sitio", default="sitio")
    p.add_argument("--sin-correo", action="store_true"); p.add_argument("--vista-previa", default=None)
    pr = sub.add_parser("probar"); pr.add_argument("url")
    sub.add_parser("correo-prueba")
    ml = sub.add_parser("ml-autorizar"); ml.add_argument("codigo"); ml.add_argument("--datos", default="datos")
    ml.add_argument("--redirect", default=None)
    co = sub.add_parser("comunidades"); co.add_argument("--sitio", default="sitio")
    co.add_argument("--sin-correo", action="store_true")
    a = ap.parse_args(argv)
    cfg = cargar_config(a.config)
    {"matriz": cmd_matriz, "tienda": cmd_tienda, "publicar": cmd_publicar,
     "probar": cmd_probar, "correo-prueba": cmd_correo_prueba, "comunidades": cmd_comunidades, "ml-autorizar": cmd_ml_autorizar}[a.cmd](cfg, a)


if __name__ == "__main__":
    main()
