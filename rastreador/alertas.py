"""Correo con las bajadas de precio desde el último aviso."""

import csv
import html
import io
import logging
import os
import smtplib
import ssl
import unicodedata
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

log = logging.getLogger(__name__)
COL = timezone(timedelta(hours=-5))


def normalizar(texto):
    t = unicodedata.normalize("NFKD", str(texto or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def pesos(v):
    return "$" + f"{v:,.0f}".replace(",", ".") if v is not None else "—"


def hora_col(iso):
    try:
        t = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return t.astimezone(COL).strftime("%d/%m %I:%M %p").lower()
    except (TypeError, ValueError):
        return iso or ""


def coincide(vig, b):
    """¿La bajada b corresponde al producto vigilado vig?"""
    tiendas = vig.get("tiendas")
    if tiendas and b["tienda"] not in tiendas:
        return False
    if vig.get("url"):
        return b["url"].split("?")[0].rstrip("/") == str(vig["url"]).split("?")[0].rstrip("/")
    palabras = [normalizar(p) for p in (vig.get("palabras") or [])]
    if not palabras:
        return False
    nombre = normalizar(b["nombre"])
    return all(p in nombre for p in palabras)


def clasificar(bajadas, cfg_alertas, vigilados):
    """Separa las bajadas en (vigiladas, generales)."""
    u_pct = float(cfg_alertas.get("umbral_porcentaje", 10))
    u_pesos = float(cfg_alertas.get("umbral_pesos", 0))
    tope = float(cfg_alertas.get("ignorar_bajadas_mayores_a", 85))
    vig, gen = [], []
    for b in bajadas:
        for v in vigilados or []:
            if coincide(v, b):
                obj = v.get("precio_objetivo")
                vig.append(dict(b, vigilado=v.get("nombre") or "", sospechosa=b["pct"] > tope,
                                objetivo=obj, llego=bool(obj) and b["ahora"] <= float(obj)))
                break
        if b["pct"] > tope:
            continue
        if b["pct"] >= u_pct and (b["antes"] - b["ahora"]) >= u_pesos:
            gen.append(b)
    vig.sort(key=lambda x: (not x["llego"], -x["pct"]))
    gen.sort(key=lambda x: -x["pct"])
    return vig, gen


def _fila(b, extra=""):
    nombre = html.escape(b["nombre"][:110])
    enlace = html.escape(b["url"]) if b["url"].startswith("https://") else ""
    nom = f'<a href="{enlace}" style="color:#0b5cad;text-decoration:none">{nombre}</a>' if enlace else nombre
    minimo = ' <span style="background:#e6f4ea;color:#137333;padding:1px 6px;border-radius:8px;font-size:11px">mínimo histórico</span>' if b.get("minimo") else ""
    return (
        "<tr>"
        f'<td style="padding:8px;border-bottom:1px solid #eee">{nom}{minimo}{extra}'
        f'<div style="color:#777;font-size:12px">{html.escape(b["tienda_nombre"])} · {hora_col(b["fecha"])}</div></td>'
        f'<td style="padding:8px;border-bottom:1px solid #eee;text-align:right;white-space:nowrap">'
        f'<s style="color:#999">{pesos(b["antes"])}</s><br><b>{pesos(b["ahora"])}</b></td>'
        f'<td style="padding:8px;border-bottom:1px solid #eee;text-align:right;color:#137333;font-weight:bold">-{b["pct"]:.0f}%</td>'
        "</tr>"
    )


def componer(vig, gen, cfg_alertas, por_tienda, url_tablero, extra_html=""):
    maximo = int(cfg_alertas.get("max_en_correo", 60))
    partes = ['<div style="font-family:Arial,Helvetica,sans-serif;max-width:680px;margin:auto;color:#222">',
              '<h2 style="margin-bottom:4px">Bajadas de precio</h2>',
              f'<p style="color:#555;margin-top:0">{len(gen)} bajadas destacadas en tiendas'
              f'{" y " + str(len(vig)) + " en tus productos vigilados" if vig else ""}. '
              'Todas comparan contra precios que el rastreador vio de verdad, no contra el "antes" de la tienda.</p>']
    tabla = '<table style="width:100%;border-collapse:collapse;font-size:14px">'
    if vig:
        partes.append('<h3 style="margin-bottom:6px">⭐ Tus productos vigilados</h3>' + tabla)
        for b in vig[:maximo]:
            extra = ""
            if b.get("objetivo"):
                extra = (' <span style="background:#fde68a;padding:1px 6px;border-radius:8px;font-size:11px">'
                         f'¡llegó a tu objetivo {pesos(float(b["objetivo"]))}!</span>' if b["llego"]
                         else f' <span style="color:#777;font-size:11px">(objetivo {pesos(float(b["objetivo"]))})</span>')
            if b.get("sospechosa"):
                extra += (' <span style="color:#a15c00;font-size:11px">(descuento inusual: '
                          'puede ser un error de la tienda, verifícalo)</span>')
            partes.append(_fila(b, extra))
        partes.append("</table>")
    if gen:
        partes.append('<h3 style="margin-bottom:6px">Mayores bajadas</h3>' + tabla)
        for b in gen[:maximo]:
            partes.append(_fila(b))
        partes.append("</table>")
        if len(gen) > maximo:
            partes.append(f'<p style="color:#555">…y {len(gen) - maximo} más en el archivo adjunto.</p>')
    if extra_html:
        partes.append(extra_html)
    if por_tienda:
        resumen = " · ".join(f"{html.escape(k)}: {v}" for k, v in sorted(por_tienda.items()))
        partes.append(f'<p style="color:#777;font-size:12px">Bajadas por tienda (todas): {resumen}</p>')
    if url_tablero:
        partes.append(f'<p><a href="{html.escape(url_tablero)}" style="background:#0b5cad;color:#fff;'
                      'padding:10px 16px;border-radius:6px;text-decoration:none">Abrir el tablero</a></p>')
    partes.append('<p style="color:#999;font-size:11px">Rastreador de precios · umbrales y vigilados '
                  'se cambian en config.yaml</p></div>')
    return "".join(partes)


def csv_adjunto(filas):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["tienda", "producto", "precio_anterior", "precio_nuevo", "descuento_%",
                "minimo_historico", "fecha_colombia", "url"])
    for b in filas:
        w.writerow([b["tienda_nombre"], b["nombre"], int(b["antes"]), int(b["ahora"]),
                    round(b["pct"], 1), "sí" if b.get("minimo") else "", hora_col(b["fecha"]), b["url"]])
    return ("﻿" + buf.getvalue()).encode("utf-8")   # BOM para que Excel abra bien las tildes


def enviar(asunto, cuerpo_html, adjunto=None):
    """adjunto: bytes de un CSV (bajadas.csv) o lista de (bytes, nombre_archivo)."""
    usuario = os.environ.get("SMTP_USUARIO")
    clave = os.environ.get("SMTP_CLAVE")
    if not usuario or not clave:
        log.warning("Correo no configurado (faltan SMTP_USUARIO / SMTP_CLAVE): no se envía nada")
        return False
    servidor = os.environ.get("SMTP_SERVIDOR") or "smtp.gmail.com"
    puerto = int(os.environ.get("SMTP_PUERTO") or 465)
    destinos = [d.strip() for d in (os.environ.get("CORREO_DESTINO") or usuario).split(",") if d.strip()]
    msg = EmailMessage()
    msg["Subject"] = asunto
    msg["From"] = f"Rastreador de precios <{usuario}>"
    msg["To"] = ", ".join(destinos)
    msg.set_content("Tu cliente de correo no muestra HTML. Abre el tablero para ver las bajadas.")
    msg.add_alternative(cuerpo_html, subtype="html")
    if adjunto:
        lista = adjunto if isinstance(adjunto, list) else [(adjunto, "bajadas.csv")]
        for datos, nombre in lista:
            msg.add_attachment(datos, maintype="text", subtype="csv", filename=nombre)
    ctx = ssl.create_default_context()
    if puerto == 465:
        with smtplib.SMTP_SSL(servidor, puerto, context=ctx, timeout=60) as s:
            s.login(usuario, clave)
            s.send_message(msg)
    else:
        with smtplib.SMTP(servidor, puerto, timeout=60) as s:
            s.starttls(context=ctx)
            s.login(usuario, clave)
            s.send_message(msg)
    log.info("Correo enviado a %s", ", ".join(destinos))
    return True
