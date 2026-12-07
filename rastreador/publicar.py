"""Junta las bases de todas las tiendas, genera los archivos del tablero y envía el correo."""

import gzip
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import zlib
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import alertas
from .almacen import ahora_iso

log = logging.getLogger(__name__)
SHARDS = 256
FILAS_POR_PARTE = 40000
DIAS_INDICE = 45        # productos no vistos en este tiempo salen del buscador
DIAS_BAJADAS = 14       # ventana de "bajadas recientes" del tablero
MAX_BAJADAS = 6000


def _n(v):
    """Precio como entero cuando no tiene decimales (archivos más livianos)."""
    if v is None:
        return None
    return int(v) if float(v).is_integer() else round(v, 2)


def shard(id_local):
    return zlib.crc32(id_local.encode("utf-8")) % SHARDS


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _abrir_bases(dir_bd, tmp):
    bases = {}
    for gz in sorted(Path(dir_bd).glob("*.db.gz")):
        tienda = gz.name[:-6]
        if tienda.startswith("_"):        # _comunidades y otros archivos auxiliares
            continue
        destino = Path(tmp) / f"{tienda}.db"
        with gzip.open(gz, "rb") as f, open(destino, "wb") as g:
            shutil.copyfileobj(f, g)
        con = sqlite3.connect(destino)
        con.row_factory = sqlite3.Row
        tablas = {f[0] for f in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"productos", "cambios", "ejecuciones"} <= tablas:
            log.warning("%s no es una base de tienda válida: se omite", gz.name)
            con.close()
            continue
        bases[tienda] = con
    return bases


def _bajadas(con, tienda, nombre_tienda, desde):
    """Bajadas netas por producto desde 'desde' (si bajó y volvió a subir, no cuenta)."""
    filas = con.execute(
        "SELECT c.id, c.fecha, c.tipo, c.precio_anterior, c.precio_nuevo, c.minimo_historico, "
        "p.nombre, p.url, p.imagen, p.precio AS actual, p.precio_lista "
        "FROM cambios c JOIN productos p ON p.id = c.id "
        "WHERE c.fecha > ? AND c.tipo IN ('baja','sube') ORDER BY c.fecha", (desde,)).fetchall()
    por_id = {}
    for f in filas:
        d = por_id.get(f["id"])
        if d is None:
            por_id[f["id"]] = d = {"antes": f["precio_anterior"], "fila": f, "minimo": 0}
        d["fila"] = f
        d["minimo"] = f["minimo_historico"] if f["tipo"] == "baja" else 0
    salida = []
    for pid, d in por_id.items():
        f = d["fila"]
        antes, ahora = d["antes"], f["precio_nuevo"]
        if not antes or ahora >= antes:
            continue
        salida.append({
            "tienda": tienda, "tienda_nombre": nombre_tienda, "id": pid, "nombre": f["nombre"] or "",
            "url": f["url"] or "", "imagen": f["imagen"] or "", "antes": antes, "ahora": ahora,
            "lista": f["precio_lista"], "pct": (antes - ahora) / antes * 100, "fecha": f["fecha"],
            "minimo": bool(d["minimo"]),
        })
    return salida


def exportar(bases, nombres, dir_salida, cfg_alertas):
    datos = Path(dir_salida) / "datos"
    if datos.exists():
        shutil.rmtree(datos)
    datos.mkdir(parents=True)
    ahora = datetime.now(timezone.utc)
    corte_indice = _iso(ahora - timedelta(days=DIAS_INDICE))
    corte_bajadas = _iso(ahora - timedelta(days=DIAS_BAJADAS))
    corte_24h = _iso(ahora - timedelta(days=1))
    tope = float(cfg_alertas.get("ignorar_bajadas_mayores_a", 85))
    resumen = {"generado": ahora_iso(), "tiendas": []}
    todas_bajadas = []

    for tienda, con in bases.items():
        nombre = nombres.get(tienda, tienda)
        ult = con.execute("SELECT * FROM ejecuciones ORDER BY fecha DESC LIMIT 1").fetchone()
        n_prod = con.execute("SELECT COUNT(*) FROM productos WHERE ultima_vez > ?", (corte_indice,)).fetchone()[0]
        b24 = con.execute("SELECT COUNT(*) FROM cambios WHERE tipo='baja' AND fecha > ?", (corte_24h,)).fetchone()[0]
        resumen["tiendas"].append({
            "id": tienda, "nombre": nombre, "productos": n_prod, "bajadas_24h": b24,
            "ultima": dict(ult) if ult else None,
        })
        # índice para el buscador, en partes de hasta FILAS_POR_PARTE filas
        filas = con.execute(
            "SELECT id, nombre, precio, precio_min, precio_max, disponible "
            "FROM productos WHERE ultima_vez > ? ORDER BY nombre", (corte_indice,)).fetchall()
        dir_i = datos / "indice" / tienda
        dir_i.mkdir(parents=True)
        partes = max(1, -(-len(filas) // FILAS_POR_PARTE))
        for n in range(partes):
            bloque = []
            for f in filas[n * FILAS_POR_PARTE:(n + 1) * FILAS_POR_PARTE]:
                loc = f["id"].split(":", 1)[1]
                bloque.append([loc, (f["nombre"] or "")[:90], _n(f["precio"]), _n(f["precio_min"]),
                               _n(f["precio_max"]), f["disponible"], shard(loc)])
            (dir_i / f"{n}.json").write_text(
                json.dumps(bloque, ensure_ascii=False, separators=(",", ":")), "utf-8")
        resumen["tiendas"][-1]["partes"] = partes
        # historial por fragmentos: {id: {"u": url, "h": [[fecha, precio], ...]}}
        dir_h = datos / "historial" / tienda
        dir_h.mkdir(parents=True)
        fragmentos = [dict() for _ in range(SHARDS)]
        for pid, url in con.execute("SELECT id, url FROM productos WHERE ultima_vez > ?", (corte_indice,)):
            loc = pid.split(":", 1)[1]
            fragmentos[shard(loc)][loc] = {"u": url or "", "h": []}
        for c in con.execute("SELECT id, fecha, precio_nuevo FROM cambios "
                             "WHERE tipo IN ('nuevo','baja','sube') ORDER BY fecha"):
            loc = c[0].split(":", 1)[1]
            reg = fragmentos[shard(loc)].get(loc)
            if reg is not None:
                reg["h"].append([c[1][:16], _n(c[2])])
        for i, frag in enumerate(fragmentos):
            (dir_h / f"{i}.json").write_text(json.dumps(frag, ensure_ascii=False, separators=(",", ":")), "utf-8")
        todas_bajadas += [b for b in _bajadas(con, tienda, nombre, corte_bajadas) if b["pct"] <= tope]

    todas_bajadas.sort(key=lambda b: -b["pct"])
    compactas = [{"t": b["tienda"], "id": b["id"].split(":", 1)[1], "n": b["nombre"][:110], "u": b["url"],
                  "i": b["imagen"], "a": b["antes"], "p": b["ahora"], "f": b["fecha"],
                  "m": int(b["minimo"]), "s": shard(b["id"].split(":", 1)[1])}
                 for b in todas_bajadas[:MAX_BAJADAS]]
    (datos / "bajadas.json").write_text(json.dumps(compactas, ensure_ascii=False, separators=(",", ":")), "utf-8")
    (datos / "resumen.json").write_text(json.dumps(resumen, ensure_ascii=False, indent=1), "utf-8")
    log.info("Tablero: %d tiendas, %d bajadas recientes", len(bases), len(compactas))


def url_base(cfg=None):
    base = ((cfg or {}).get("sitio") or {}).get("url") or os.environ.get("URL_SITIO") or ""
    if not base:
        repo = os.environ.get("GITHUB_REPOSITORY", "")
        if "/" in repo:
            dueno, nombre = repo.split("/", 1)
            base = f"https://{dueno.lower()}.github.io/{nombre}/"
    return base if not base or base.endswith("/") else base + "/"


def url_tablero(cfg=None):
    if os.environ.get("URL_TABLERO"):
        return os.environ["URL_TABLERO"]
    base = url_base(cfg)
    return base + "tablero/" if base else ""


def correo(bases, nombres, dir_sitio, cfg, enviar=True):
    ruta_estado = Path(dir_sitio) / "estado.json"
    estado = json.loads(ruta_estado.read_text("utf-8")) if ruta_estado.exists() else {}
    ahora = datetime.now(timezone.utc)
    desde = estado.get("ultimo_correo") or _iso(ahora - timedelta(days=1))
    desde = max(desde, _iso(ahora - timedelta(days=3)))     # nunca más de 3 días de atraso
    cfg_al = cfg.get("alertas") or {}
    bajadas = []
    for tienda, con in bases.items():
        bajadas += _bajadas(con, tienda, nombres.get(tienda, tienda), desde)
    vig, gen = alertas.clasificar(bajadas, cfg_al, cfg.get("vigilados") or [])
    por_tienda = Counter(b["tienda_nombre"] for b in bajadas)
    log.info("Desde %s: %d bajadas, %d destacadas, %d vigiladas", desde, len(bajadas), len(gen), len(vig))

    from . import comunidades as com
    cc = cfg.get("comunidades") or {}
    pubs = (com.recientes(Path(dir_sitio) / "bd" / "_comunidades.db.gz", desde)
            if cc.get("resumen_en_correo", True) else [])
    hay = bool(vig or gen or pubs)
    resultado = {"vigiladas": vig, "generales": gen, "comunidades": pubs, "enviado": False}
    if hay or cfg_al.get("enviar_si_no_hay_novedades"):
        llegaron = sum(1 for v in vig if v["llego"])
        if llegaron:
            asunto = f"🎯 {llegaron} producto(s) llegaron a tu precio objetivo"
        elif vig:
            asunto = f"⭐ Bajó el precio de {len(vig)} producto(s) que vigilas"
        elif gen:
            asunto = f"📉 {len(gen)} bajadas de precio (hasta -{gen[0]['pct']:.0f}%)"
        elif pubs:
            asunto = f"📣 {len(pubs)} ofertas nuevas en comunidades"
        else:
            asunto = "Rastreador de precios: sin bajadas destacadas"
        cuerpo = alertas.componer(vig, gen, cfg_al, por_tienda, url_tablero(cfg),
                                  extra_html=com.seccion_resumen(pubs, int(cc.get("max_en_correo", 40))))
        resultado["asunto"], resultado["html"] = asunto, cuerpo
        if enviar:
            try:
                adjuntos = ([(alertas.csv_adjunto(gen), "bajadas.csv")] if gen else []) + \
                           ([(com.csv_publicaciones(pubs), "comunidades.csv")] if pubs else [])
                resultado["enviado"] = alertas.enviar(asunto, cuerpo, adjuntos or None)
            except Exception as e:      # el tablero se publica igual; se reintenta en la próxima
                log.error("No se pudo enviar el correo: %s", e)
                resultado["error"] = str(e)
                return resultado
    estado["ultimo_correo"] = _iso(ahora)
    ruta_estado.write_text(json.dumps(estado, indent=1), "utf-8")
    return resultado


def publicar(dir_sitio, cfg, plantilla=None, enviar=True):
    dir_sitio = Path(dir_sitio)
    nombres = {t["id"]: t.get("nombre", t["id"]) for t in cfg.get("tiendas") or []}
    with tempfile.TemporaryDirectory() as tmp:
        bases = _abrir_bases(dir_sitio / "bd", tmp)
        inactivas = {t["id"] for t in cfg.get("tiendas") or [] if t.get("activa", True) is False}
        for t in inactivas & set(bases):      # tiendas pausadas: no salen en el tablero ni en el correo
            bases.pop(t).close()
        if not bases:
            log.warning("No hay bases de datos todavía en %s/bd", dir_sitio)
        exportar(bases, nombres, dir_sitio, cfg.get("alertas") or {})
        from .comunidades import exportar as exportar_comunidades
        exportar_comunidades(dir_sitio / "bd" / "_comunidades.db.gz", dir_sitio / "datos" / "comunidades.json")
        res = correo(bases, nombres, dir_sitio, cfg, enviar=enviar)
        try:
            res["sitio"] = sitio_publico(bases, nombres, dir_sitio, cfg, publicar_canal=enviar)
        except Exception:      # el tablero personal y el correo no deben caerse por el sitio público
            log.exception("No se pudo generar el sitio público")
        for con in bases.values():
            con.close()
    if plantilla and Path(plantilla).exists():
        (dir_sitio / "tablero").mkdir(exist_ok=True)
        texto = Path(plantilla).read_text("utf-8")
        texto = texto.replace("`datos/", "`../datos/").replace('"datos/', '"../datos/')
        (dir_sitio / "tablero" / "index.html").write_text(texto, "utf-8")
    (dir_sitio / ".nojekyll").touch()
    return res


def estadisticas_tienda(con, tienda, nombre, tcfg, ahora, dias_maduro=14):
    """Cifras para la comparación entre tiendas."""
    i = lambda d: _iso(ahora - timedelta(days=d))
    uno = lambda sql, *a: con.execute(sql, a).fetchone()[0] or 0
    seguidos = uno("SELECT COUNT(*) FROM productos WHERE ultima_vez > ?", i(DIAS_INDICE))
    bajadas7 = uno("SELECT COUNT(*) FROM cambios WHERE tipo = 'baja' AND fecha > ?", i(7))
    subidas7 = uno("SELECT COUNT(*) FROM cambios WHERE tipo = 'sube' AND fecha > ?", i(7))
    # Precios "antes" (tachados) que muestra la tienda hoy, en productos que llevamos >= 14 días siguiendo:
    # ¿alguna vez vimos el producto a ese precio (o casi)?
    maduros = uno("SELECT COUNT(*) FROM productos WHERE ultima_vez > ? AND precio_lista > precio "
                  "AND primera_vez < ?", i(2), i(dias_maduro))
    respaldados = uno("SELECT COUNT(*) FROM productos WHERE ultima_vez > ? AND precio_lista > precio "
                      "AND primera_vez < ? AND precio_max >= precio_lista * 0.95", i(2), i(dias_maduro))
    con_antes = uno("SELECT COUNT(*) FROM productos WHERE ultima_vez > ? AND precio_lista > precio", i(2))
    ult = con.execute("SELECT fecha, completo FROM ejecuciones ORDER BY fecha DESC LIMIT 1").fetchone()
    return {"id": tienda, "nombre": nombre, "url": tcfg.get("url", ""), "seguidos": seguidos,
            "bajadas7": bajadas7, "subidas7": subidas7, "con_antes": con_antes,
            "antes_maduros": maduros, "antes_respaldados": respaldados,
            "ultima": ult[0] if ult else "", "completo": bool(ult[1]) if ult else False}


def sitio_publico(bases, nombres, dir_sitio, cfg, publicar_canal=True):
    from . import canal, sitio, verificar
    cs = dict(cfg.get("sitio") or {})
    if cs.get("activo") is False:
        return None
    cs["url"] = url_base(cfg)
    ofertas, productos, primera, por_tienda = [], 0, None, {}
    ahora_dt = datetime.now(timezone.utc)
    corte = _iso(ahora_dt - timedelta(days=DIAS_INDICE))
    for tienda, con in bases.items():
        tcfg = next((t for t in cfg.get("tiendas") or [] if t["id"] == tienda), {})
        alias = tcfg.get("vendedores") or [nombres.get(tienda, tienda)]
        ofertas += verificar.analizar_tienda(con, tienda, nombres.get(tienda, tienda), cs, alias=alias)
        por_tienda[tienda] = estadisticas_tienda(con, tienda, nombres.get(tienda, tienda), tcfg, ahora_dt)
        productos += por_tienda[tienda]["seguidos"]
        p = con.execute("SELECT MIN(primera_vez) FROM productos").fetchone()[0]
        if p and (primera is None or p < primera):
            primera = p
    ahora = datetime.now(timezone.utc)
    dias = (ahora - datetime.strptime(primera, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds() / 86400 if primera else 0
    stats = {"productos": productos, "tiendas": len(bases), "generado": ahora_iso(), "dias_historial": dias,
             "por_tienda": por_tienda}
    res = sitio.generar(ofertas, stats, cs, dir_sitio)
    if publicar_canal:
        ruta_estado = Path(dir_sitio) / "estado.json"
        estado = json.loads(ruta_estado.read_text("utf-8")) if ruta_estado.exists() else {}
        canal.publicar(res["validas"], res["base"], estado, cs)
        ruta_estado.write_text(json.dumps(estado, indent=1), "utf-8")
    return {"comprobadas": sum(o["veredicto"] == "real" for o in res["validas"]),
            "observacion": sum(o["veredicto"] == "observacion" for o in res["validas"]),
            "infladas": len(res["inflados"])}
