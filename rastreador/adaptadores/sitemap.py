"""Tiendas sin API pública (Alkosto, Ktronix, Falabella, Homecenter…).

1. Lee el mapa del sitio (sitemap.xml, o los que anuncie robots.txt) y guarda las URLs de producto.
2. En cada ejecución revisa una tanda de páginas (las que lleven más tiempo sin revisar),
   así el catálogo completo se recorre en varias ejecuciones sin saturar la tienda.
3. Los productos de la lista de vigilados se revisan en TODAS las ejecuciones.
"""

import hashlib
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

from .. import Producto
from ..extraer import extraer_producto

log = logging.getLogger(__name__)
RE_LOC = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?\s*(.*?)\s*(?:\]\]>)?\s*</loc>", re.S | re.I)


class Sitemap:
    def __init__(self, cfg, cliente, almacen, limite, hilos=4, urls_vigiladas=()):
        self.cfg = cfg
        self.id = cfg["id"]
        self.base = cfg["url"].rstrip("/")
        self.cliente = cliente
        self.almacen = almacen
        self.limite = limite
        self.hilos = hilos
        self.patron = re.compile(cfg.get("patron_url") or ".")
        self.filtro = re.compile(cfg["filtro_sitemap"], re.I) if cfg.get("filtro_sitemap") else None
        self.vigiladas = [u for u in urls_vigiladas if u.startswith(self.base)]
        self.completo = True

    # ---------- descubrimiento de URLs ----------
    def _sitemaps_iniciales(self):
        if self.cfg.get("sitemaps"):
            return list(self.cfg["sitemaps"])
        robots = self.cliente.texto(f"{self.base}/robots.txt") or ""
        encontrados = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots)
        return encontrados or [f"{self.base}/sitemap.xml"]

    def _leer_sitemap(self, url, salida, vistos, profundidad=0):
        if url in vistos or profundidad > 4 or time.monotonic() > self.limite:
            return
        vistos.add(url)
        xml = self.cliente.texto(url)
        if not xml:
            log.warning("%s: no se pudo leer %s", self.id, url)
            return
        locs = [l.replace("&amp;", "&") for l in RE_LOC.findall(xml)]
        if "<sitemapindex" in xml[:2000].lower() or "<sitemapindex" in xml.lower()[:20000]:
            hijos = locs
            if self.filtro:
                filtrados = [h for h in hijos if self.filtro.search(h)]
                hijos = filtrados or hijos
            for h in hijos:
                self._leer_sitemap(h, salida, vistos, profundidad + 1)
        else:
            salida.update(l for l in locs if self.patron.search(l))

    def actualizar_urls(self):
        dias = float(self.cfg.get("dias_refresco_urls", 3))
        ultima = self.almacen.leer_estado("urls_actualizadas")
        if ultima and self.almacen.total_urls() > 0:
            t = datetime.strptime(ultima, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - t < timedelta(days=dias):
                return
        urls = set()
        for sm in self._sitemaps_iniciales():
            self._leer_sitemap(sm, urls, set())
        if urls:
            self.almacen.agregar_urls(sorted(urls))
            self.almacen.guardar_estado("urls_actualizadas", self.almacen.fecha)
            log.info("%s: %d URLs de producto en el sitemap (%d en la base)",
                     self.id, len(urls), self.almacen.total_urls())
        else:
            log.warning("%s: el sitemap no devolvió URLs de producto", self.id)

    # ---------- rastreo ----------
    def _procesar(self, url):
        html = self.cliente.texto(url)
        if html is None:
            return url, None
        return url, extraer_producto(html, url)

    def recorrer(self):
        self.actualizar_urls()
        n = int(self.cfg.get("paginas_por_ejecucion", 3000))
        lote = list(dict.fromkeys(self.vigiladas + self.almacen.urls_pendientes(n)))
        if not lote:
            raise RuntimeError(f"{self.id}: no hay URLs de producto para revisar "
                               "(revisa 'sitemaps' / 'patron_url' en config.yaml)")
        log.info("%s: revisando %d páginas (de %d conocidas)", self.id, len(lote),
                 self.almacen.total_urls())
        sin_precio = 0
        with ThreadPoolExecutor(self.hilos) as pool:
            futuros = {}
            pendientes = iter(lote)
            # se envían de a poco para poder parar a tiempo
            for _ in range(self.hilos * 3):
                u = next(pendientes, None)
                if u:
                    futuros[pool.submit(self._procesar, u)] = u
            while futuros:
                hecho = next(as_completed(futuros))
                futuros.pop(hecho)
                url, datos = hecho.result()
                self.almacen.marcar_url(url, datos is not None)
                if datos:
                    sku = datos.get("sku") or hashlib.md5(url.encode()).hexdigest()[:12]
                    yield Producto(
                        id=f"{self.id}:{sku}",
                        nombre=datos.get("nombre") or "",
                        precio=datos["precio"],
                        precio_lista=datos.get("precio_lista"),
                        url=url,
                        disponible=datos.get("disponible", True),
                        marca=datos.get("marca") or "",
                        imagen=datos.get("imagen") or "",
                    )
                else:
                    sin_precio += 1
                if time.monotonic() < self.limite:
                    u = next(pendientes, None)
                    if u:
                        futuros[pool.submit(self._procesar, u)] = u
                else:
                    self.completo = False
        if sin_precio:
            log.warning("%s: %d páginas sin precio legible", self.id, sin_precio)
        if sin_precio > 0.8 * len(lote):
            self.completo = False
            log.error("%s: más del 80%% de las páginas no tuvo precio; puede que el sitio "
                      "bloquee el rastreo o haya cambiado su estructura", self.id)
