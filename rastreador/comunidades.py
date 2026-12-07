"""Ofertas publicadas por comunidades de descuentos (PROMOCAJITA, Ofertu…) en sus canales
públicos de Telegram, leídos desde la vista web https://t.me/s/<canal>.

- Guarda cada publicación en bd/_comunidades.db.
- Avisa por correo (de inmediato) cuando una publicación nueva coincide con tus vigilados
  o con las palabras de `comunidades.palabras` en config.yaml.
"""

import gzip
import html as htmlmod
import json
import logging
import re
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import alertas
from .extraer import parse_precio

log = logging.getLogger(__name__)

ESQUEMA = """
CREATE TABLE IF NOT EXISTS publicaciones(
    id TEXT PRIMARY KEY,            -- canal/numero
    comunidad TEXT, canal TEXT, numero INTEGER, fecha TEXT,
    texto TEXT, titulo TEXT, precio REAL, moneda TEXT, cupon TEXT,
    enlace TEXT, imagen TEXT, avisado INTEGER DEFAULT 0, visto TEXT
);
CREATE INDEX IF NOT EXISTS ix_pub_fecha ON publicaciones(fecha);
"""

RE_PRECIO = re.compile(r"(US\$|USD\s*\$?|\$)\s?(\d[\d.,]*)\s*(USD|US|COP)?", re.I)
RE_CUPON = re.compile(r"(?i:aplica[r]?\s+(?:el\s+(?:cup[oó]n|c[oó]digo)\s+)?)\*?([A-Za-z0-9]{4,20})\b"
                      r"|(?i:cup[oó]n|c[oó]digo)\W{0,6}([A-Z0-9]{5,20})\b")
RE_HREF = re.compile(r'href="([^"]+)"')


def _limpiar(fragmento):
    t = re.sub(r"<br\s*/?>", "\n", fragmento, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    return htmlmod.unescape(t).strip()


def _titulo(texto):
    for linea in texto.splitlines():
        l = re.sub(r"#\w+", "", linea)
        l = re.sub(r"^\W*(US\$|\$)\s?[\d.,]+\s*(USD|COP)?\s*-\s*", "", l.strip())
        l = re.sub(r"[^\w$.,%\"'()/+\- áéíóúñÁÉÍÓÚÑüÜ]", " ", l)
        l = re.sub(r"\s+", " ", l).strip(" -")
        if len(re.sub(r"[\W\d_]", "", l)) >= 6:
            return l[:160]
    return texto[:160]


def precio_de(texto):
    m = RE_PRECIO.search(texto)
    if not m:
        return None, None
    usd = "US" in (m.group(1) + (m.group(3) or "")).upper()
    valor = parse_precio(m.group(2).rstrip(".,"))
    return valor, ("USD" if usd else "COP")


def parsear(html, canal):
    """Devuelve las publicaciones de una página t.me/s/<canal>."""
    salida = []
    trozos = html.split('data-post="')[1:]
    for trozo in trozos:
        ident = trozo.split('"', 1)[0]
        if "/" not in ident:
            continue
        try:
            numero = int(ident.split("/")[-1])
        except ValueError:
            continue
        m = re.search(r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', trozo, re.S)
        if not m:
            continue
        crudo = m.group(1)
        texto = _limpiar(crudo)
        enlaces = [htmlmod.unescape(h) for h in RE_HREF.findall(crudo)
                   if h.startswith("http") and "t.me/" not in h]
        f = re.search(r'<time[^>]*datetime="([^"]+)"', trozo)
        fecha = ""
        if f:
            try:
                fecha = datetime.fromisoformat(f.group(1)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                fecha = ""
        img = re.search(r"background-image:url\('([^']+)'\)", trozo)
        precio, moneda = precio_de(texto)
        cupon = RE_CUPON.search(texto)
        cupon = (cupon.group(1) or cupon.group(2)) if cupon else ""
        if alertas.normalizar(cupon) in {"para", "este", "esta", "cupon", "codigo", "descuento", "promo", "tarjeta"}:
            cupon = ""
        salida.append({
            "id": ident, "canal": canal, "numero": numero, "fecha": fecha, "texto": texto[:1500],
            "titulo": _titulo(texto), "precio": precio, "moneda": moneda,
            "cupon": cupon,
            "enlace": enlaces[0] if enlaces else f"https://t.me/{ident}",
            "imagen": img.group(1) if img else "",
        })
    return salida


def coincide(texto, vigilados, palabras_extra):
    n = alertas.normalizar(texto)
    for v in vigilados or []:
        pals = [alertas.normalizar(p) for p in v.get("palabras") or []]
        if pals and all(p in n for p in pals):
            return v.get("nombre") or " ".join(v.get("palabras"))
    for p in palabras_extra or []:
        grupo = p if isinstance(p, list) else str(p).split()
        pals = [alertas.normalizar(x) for x in grupo]
        if pals and all(x in n for x in pals):
            return " ".join(grupo)
    return None


class Comunidades:
    def __init__(self, ruta_gz, cliente):
        self.ruta_gz = Path(ruta_gz)
        self.ruta = self.ruta_gz.with_suffix("")          # _comunidades.db
        if self.ruta_gz.exists():
            with gzip.open(self.ruta_gz, "rb") as f, open(self.ruta, "wb") as g:
                shutil.copyfileobj(f, g)
        self.primera_vez = not self.ruta.exists()
        self.con = sqlite3.connect(self.ruta)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(ESQUEMA)
        self.cliente = cliente

    def ultimo(self, canal):
        f = self.con.execute("SELECT MAX(numero) FROM publicaciones WHERE canal=?", (canal,)).fetchone()
        return f[0] or 0

    def leer_canal(self, comunidad, canal, max_paginas=5):
        ultimo = self.ultimo(canal)
        nuevas, url = [], f"https://t.me/s/{canal}"
        for _ in range(max_paginas if ultimo else 1):
            html = self.cliente.texto(url)
            if not html:
                log.warning("%s: no se pudo leer %s", comunidad, url)
                break
            pubs = parsear(html, canal)
            if not pubs:
                break
            nuevas += [p for p in pubs if p["numero"] > ultimo]
            menor = min(p["numero"] for p in pubs)
            if menor <= ultimo:
                break
            url = f"https://t.me/s/{canal}?before={menor}"
        ahora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for p in nuevas:
            self.con.execute(
                "INSERT OR IGNORE INTO publicaciones(id,comunidad,canal,numero,fecha,texto,titulo,precio,"
                "moneda,cupon,enlace,imagen,avisado,visto) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (p["id"], comunidad, canal, p["numero"], p["fecha"] or ahora, p["texto"], p["titulo"],
                 p["precio"], p["moneda"], p["cupon"], p["enlace"], p["imagen"],
                 1 if self.primera_vez else 0, ahora))
        self.con.commit()
        log.info("%s (@%s): %d publicaciones nuevas", comunidad, canal, len(nuevas))
        return len(nuevas)

    def pendientes(self, vigilados, palabras_extra):
        filas = self.con.execute(
            "SELECT * FROM publicaciones WHERE avisado=0 ORDER BY fecha").fetchall()
        coinciden, todas = [], [f["id"] for f in filas]
        for f in filas:
            motivo = coincide(f["texto"], vigilados, palabras_extra)
            if motivo:
                coinciden.append(dict(f, motivo=motivo))
        return coinciden, todas

    def marcar_avisadas(self, ids):
        self.con.executemany("UPDATE publicaciones SET avisado=1 WHERE id=?", ((i,) for i in ids))
        self.con.commit()

    def cerrar(self, dias_guardar=120):
        corte = (datetime.now(timezone.utc) - timedelta(days=dias_guardar)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.con.execute("DELETE FROM publicaciones WHERE fecha < ?", (corte,))
        self.con.commit()
        self.con.execute("VACUUM")
        self.con.close()
        with open(self.ruta, "rb") as f, gzip.open(self.ruta_gz, "wb") as g:
            shutil.copyfileobj(f, g)
        self.ruta.unlink()


def formato_precio(p):
    if not p.get("precio"):
        return ""
    if p.get("moneda") == "USD":
        return f"US${p['precio']:,.2f}".replace(".00", "")
    return alertas.pesos(p["precio"])


def correo_html(pubs, url_tablero=""):
    partes = ['<div style="font-family:Arial,Helvetica,sans-serif;max-width:680px;margin:auto;color:#222">',
              f'<h2 style="margin-bottom:4px">📣 {len(pubs)} oferta(s) de comunidades para ti</h2>',
              '<table style="width:100%;border-collapse:collapse;font-size:14px">']
    for p in pubs:
        enlace = p["enlace"] if str(p["enlace"]).startswith("https://") else f"https://t.me/{p['id']}"
        cupon = (f' · cupón <b style="background:#fde68a;padding:0 4px">{htmlmod.escape(p["cupon"])}</b>'
                 if p.get("cupon") else "")
        partes.append(
            "<tr><td style=\"padding:8px;border-bottom:1px solid #eee\">"
            f'<a href="{htmlmod.escape(enlace)}" style="color:#0b5cad;text-decoration:none">'
            f'{htmlmod.escape(p["titulo"])}</a>'
            f'<div style="color:#777;font-size:12px">{htmlmod.escape(p["comunidad"])} · '
            f'{alertas.hora_col(p["fecha"])} · coincide con “{htmlmod.escape(p["motivo"])}”{cupon}</div></td>'
            f'<td style="padding:8px;border-bottom:1px solid #eee;text-align:right;white-space:nowrap">'
            f'<b>{formato_precio(p)}</b></td></tr>')
    partes.append("</table>")
    if url_tablero:
        partes.append(f'<p><a href="{htmlmod.escape(url_tablero)}#comunidades">Ver todas en el tablero</a></p>')
    partes.append('<p style="color:#999;font-size:11px">Publicaciones de canales públicos de Telegram. '
                  'Revisa el precio y las condiciones en la tienda antes de comprar.</p></div>')
    return "".join(partes)


def recientes(ruta_gz, desde):
    """Todas las publicaciones guardadas después de 'desde' (para el resumen del correo)."""
    ruta_gz = Path(ruta_gz)
    if not ruta_gz.exists():
        return []
    tmp = ruta_gz.with_name("_resumen_comunidades.db")
    with gzip.open(ruta_gz, "rb") as f, open(tmp, "wb") as g:
        shutil.copyfileobj(f, g)
    con = sqlite3.connect(tmp)
    con.row_factory = sqlite3.Row
    filas = [dict(f) for f in con.execute(
        "SELECT * FROM publicaciones WHERE visto > ? ORDER BY fecha DESC", (desde,))]
    con.close()
    tmp.unlink()
    return filas


def csv_publicaciones(pubs):
    import csv, io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["comunidad", "fecha_colombia", "oferta", "precio", "moneda", "cupon", "enlace"])
    for p in pubs:
        w.writerow([p["comunidad"], alertas.hora_col(p["fecha"]), p["titulo"], p["precio"] or "",
                    p["moneda"] or "", p["cupon"] or "", p["enlace"]])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def seccion_resumen(pubs, maximo=40):
    if not pubs:
        return ""
    partes = [f'<h3 style="margin-bottom:6px">📣 Comunidades: {len(pubs)} ofertas nuevas</h3>',
              '<table style="width:100%;border-collapse:collapse;font-size:13px">']
    con_cupon = [p for p in pubs if p.get("cupon")]
    resto = [p for p in pubs if not p.get("cupon")]
    for p in (con_cupon + resto)[:maximo]:
        enlace = p["enlace"] if str(p["enlace"]).startswith("https://") else f"https://t.me/{p['id']}"
        cupon = f' · cupón <b>{htmlmod.escape(p["cupon"])}</b>' if p.get("cupon") else ""
        partes.append(
            f'<tr><td style="padding:6px;border-bottom:1px solid #eee"><a href="{htmlmod.escape(enlace)}" '
            f'style="color:#0b5cad;text-decoration:none">{htmlmod.escape(p["titulo"][:110])}</a>'
            f'<div style="color:#777;font-size:11px">{htmlmod.escape(p["comunidad"])} · {alertas.hora_col(p["fecha"])}{cupon}</div></td>'
            f'<td style="padding:6px;border-bottom:1px solid #eee;text-align:right;white-space:nowrap">{formato_precio(p)}</td></tr>')
    partes.append("</table>")
    if len(pubs) > maximo:
        partes.append(f'<p style="color:#555;font-size:12px">…y {len(pubs) - maximo} más en el adjunto comunidades.csv.</p>')
    return "".join(partes)


def exportar(ruta_gz, destino, dias=7, maximo=2000):
    """Publicaciones recientes para la pestaña 'Comunidades' del tablero."""
    ruta_gz = Path(ruta_gz)
    if not ruta_gz.exists():
        Path(destino).write_text("[]", "utf-8")
        return
    tmp = ruta_gz.with_name("_exportar_comunidades.db")
    with gzip.open(ruta_gz, "rb") as f, open(tmp, "wb") as g:
        shutil.copyfileobj(f, g)
    con = sqlite3.connect(tmp)
    con.row_factory = sqlite3.Row
    corte = (datetime.now(timezone.utc) - timedelta(days=dias)).strftime("%Y-%m-%dT%H:%M:%SZ")
    filas = con.execute("SELECT * FROM publicaciones WHERE fecha > ? ORDER BY fecha DESC LIMIT ?",
                        (corte, maximo)).fetchall()
    datos = [{"c": f["comunidad"], "id": f["id"], "f": f["fecha"], "t": f["titulo"], "x": f["texto"][:400],
              "p": f["precio"], "m": f["moneda"], "k": f["cupon"], "u": f["enlace"], "i": f["imagen"]}
             for f in filas]
    con.close()
    tmp.unlink()
    Path(destino).write_text(json.dumps(datos, ensure_ascii=False, separators=(",", ":")), "utf-8")
