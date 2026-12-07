"""Publica automáticamente las mejores rebajas comprobadas en un canal de Telegram.

Requiere dos secretos en GitHub:
  TELEGRAM_BOT_TOKEN  token del bot (lo da @BotFather)
  TELEGRAM_CANAL      @nombre_del_canal (el bot debe ser administrador del canal)
"""

import html
import logging
import os

import requests

from .sitio import pesos, pct, texto_veredicto

log = logging.getLogger(__name__)


def mensaje(o, base_url):
    enlace = f"{base_url}oferta/{o['slug']}.html"
    minimo = "\n🏆 Precio más bajo registrado" if o["minimo"] else ""
    return (f"<b>{html.escape(o['nombre'][:180])}</b>\n"
            f"🏷 <b>{pesos(o['precio'])}</b> en {html.escape(o['tienda_nombre'])}\n"
            f"✅ Rebaja de verdad: {pct(o['real'])} menos que su precio usual ({pesos(o['referencia'])}){minimo}\n\n"
            f"<a href=\"{html.escape(enlace)}\">Ver historial y comprar</a>")


def publicar(ofertas, base_url, estado, cfg):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    canal = os.environ.get("TELEGRAM_CANAL")
    if not token or not canal:
        log.info("Canal de Telegram no configurado: no se publica")
        return 0
    ya = set(estado.get("publicadas_canal") or [])
    maximo = int(cfg.get("publicaciones_por_ejecucion", 8))
    incluir_obs = bool(cfg.get("publicar_en_observacion", False))
    candidatas = [o for o in ofertas if (o["veredicto"] == "real" or (incluir_obs and o["veredicto"] == "observacion"))
                  and f"{o['slug']}@{o['precio']:.0f}" not in ya][:maximo]
    enviadas = 0
    for o in candidatas:
        clave = f"{o['slug']}@{o['precio']:.0f}"
        foto = o["imagen"] if str(o["imagen"]).startswith("https://") else None
        datos = {"chat_id": canal, "parse_mode": "HTML"}
        try:
            if foto:
                r = requests.post(f"https://api.telegram.org/bot{token}/sendPhoto",
                                  data=dict(datos, photo=foto, caption=mensaje(o, base_url)), timeout=30)
            if not foto or not r.ok:     # si la imagen falla, se envía solo el texto
                r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                                  data=dict(datos, text=mensaje(o, base_url)), timeout=30)
            if r.ok:
                ya.add(clave)
                enviadas += 1
            else:
                log.warning("Telegram rechazó la publicación: %s %s", r.status_code, r.text[:200])
        except requests.RequestException as err:
            log.warning("No se pudo publicar en Telegram: %s", err)
    estado["publicadas_canal"] = list(ya)[-3000:]
    log.info("Canal de Telegram: %d publicaciones nuevas", enviadas)
    return enviadas
