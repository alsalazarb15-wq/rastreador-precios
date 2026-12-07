"""Tiendas VTEX (Éxito, Carulla, Olímpica, D1, Jumbo, Metro…).

Usa la API pública del catálogo:
  /api/catalog_system/pub/category/tree/N             -> árbol de categorías
  /api/catalog_system/pub/products/search?fq=C:/a/b/   -> productos (50 por página)
VTEX no deja pasar de 2.500 resultados por consulta; si una categoría tiene más,
se parte por rangos de precio (fq=P:[a TO b]) hasta que cada parte quepa.
"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote

from .. import Producto

log = logging.getLogger(__name__)

POR_PAGINA = 50
TOPE_VTEX = 2500
PRECIO_MAX = 200_000_000


def _total(resp, recibidos):
    """Lee el total del encabezado 'resources: 0-49/1234'."""
    if resp is not None:
        rec = resp.headers.get("resources") or resp.headers.get("Resources")
        if rec and "/" in rec:
            try:
                return int(rec.split("/")[-1])
            except ValueError:
                pass
    return None if recibidos >= POR_PAGINA else recibidos


def _hojas(arbol, ruta=""):
    for nodo in arbol or []:
        r = f"{ruta}{nodo['id']}/"
        hijos = nodo.get("children") or []
        if hijos:
            yield from _hojas(hijos, r)
        else:
            yield "/" + r, nodo.get("name", "")


def convertir(prod, tienda):
    """Un producto VTEX puede tener varios SKUs (items) y varios vendedores (sellers)."""
    categoria = ""
    cats = prod.get("categories") or []
    if cats:
        categoria = cats[0].strip("/").split("/")[-1]
    for item in prod.get("items") or []:
        ofertas = []
        for s in item.get("sellers") or []:
            co = s.get("commertialOffer") or {}
            precio = co.get("Price") or 0
            if precio <= 0:
                continue
            disp = (co.get("AvailableQuantity") or 0) > 0 or co.get("IsAvailable") is True
            ofertas.append((not disp, not s.get("sellerDefault"), precio, co.get("ListPrice"),
                            s.get("sellerName") or "", disp))
        if not ofertas:
            continue
        # El precio que muestra la página es el del vendedor por defecto (la propia tienda casi siempre).
        # Usarlo evita "bajadas" falsas cuando aparece o desaparece un vendedor del marketplace.
        ofertas.sort(key=lambda o: (o[0], o[1], o[2]))
        _, _, precio, lista, vendedor, disp = ofertas[0]
        nombre = prod.get("productName") or item.get("name") or ""
        nom_item = item.get("nameComplete") or item.get("name") or ""
        if len(prod.get("items") or []) > 1 and nom_item and nom_item.lower() not in nombre.lower():
            nombre = f"{nombre} - {nom_item}"
        imagen = ""
        imgs = item.get("images") or []
        if imgs:
            imagen = imgs[0].get("imageUrl", "")
        yield Producto(
            id=f"{tienda}:{item.get('itemId')}",
            nombre=nombre.strip(),
            precio=float(precio),
            precio_lista=float(lista) if lista else None,
            url=prod.get("link") or "",
            disponible=bool(disp),
            marca=prod.get("brand") or "",
            vendedor=vendedor,
            categoria=categoria,
            imagen=imagen,
        )


class Vtex:
    def __init__(self, cfg, cliente, almacen, limite, hilos=4):
        self.cfg = cfg
        self.id = cfg["id"]
        self.base = cfg["url"].rstrip("/")
        self.cliente = cliente
        self.almacen = almacen
        self.limite = limite          # time.monotonic() tope
        self.hilos = hilos
        self.completo = True
        self.extra = f"&sc={cfg['canal']}" if cfg.get("canal") else ""

    def _url(self, fqs, desde, hasta, orden="OrderByPriceASC"):
        q = "&".join("fq=" + quote(f, safe=":/[]") for f in fqs)
        return (f"{self.base}/api/catalog_system/pub/products/search?{q}"
                f"&O={orden}&_from={desde}&_to={hasta}{self.extra}")

    def _pagina(self, fqs, desde, orden="OrderByPriceASC"):
        datos, resp = self.cliente.json(self._url(fqs, desde, desde + POR_PAGINA - 1, orden))
        if not isinstance(datos, list):
            return None, resp
        return datos, resp

    def _rango(self, fq_cat, lo, hi):
        fqs = [fq_cat] if (lo, hi) == (0, PRECIO_MAX) else [fq_cat, f"P:[{lo} TO {hi}]"]
        datos, resp = self._pagina(fqs, 0)
        if datos is None:
            self.completo = False
            return fqs, None, None
        return fqs, datos, _total(resp, len(datos))

    def _particiones(self, fq_cat, lo=0, hi=PRECIO_MAX, profundidad=0, previo=None):
        """Devuelve (filtros, primera_pagina, total). Parte por precio mientras haya más de 2.500."""
        fqs, datos, total = previo or self._rango(fq_cat, lo, hi)
        if datos is None:
            return
        if total is None or total <= TOPE_VTEX or hi - lo < 2 or profundidad > 20:
            yield fqs, datos, total
            return
        # corte geométrico: los precios se reparten en escala logarítmica
        base_lo = max(lo, 1000)
        medio = int((base_lo * hi) ** 0.5) if hi / base_lo > 4 else (lo + hi) // 2
        medio = min(max(medio, lo), hi - 1)
        izq = self._rango(fq_cat, lo, medio)
        der = self._rango(fq_cat, medio + 1, hi)
        ti, td = izq[2] or 0, der[2] or 0
        if ti + td > total * 1.5:
            # la tienda ignora el filtro de precio en esta categoría: no sirve seguir partiendo
            yield fqs, datos, total
            return
        yield from self._particiones(fq_cat, lo, medio, profundidad + 1, izq)
        yield from self._particiones(fq_cat, medio + 1, hi, profundidad + 1, der)

    def recorrer(self):
        arbol, resp = self.cliente.json(f"{self.base}/api/catalog_system/pub/category/tree/3")
        if not isinstance(arbol, list) or not arbol:
            _, r2 = self.cliente.json(
                f"{self.base}/api/catalog_system/pub/products/search?ft=arroz&_from=0&_to=0{self.extra}")
            def estado(r):
                if r is None:
                    return "sin conexión"
                cuerpo = (r.text or "")[:160].replace("\n", " ")
                return f"HTTP {r.status_code} ({r.headers.get('server', '?')}) {cuerpo}"
            raise RuntimeError(f"No se pudo leer el árbol de categorías de {self.base}: {estado(resp)} | "
                               f"búsqueda de prueba: {estado(r2)}")
        hojas = list(_hojas(arbol))
        log.info("%s: %d categorías", self.id, len(hojas))
        with ThreadPoolExecutor(self.hilos) as pool:
            for i, (ruta, nombre_cat) in enumerate(hojas, 1):
                if time.monotonic() > self.limite:
                    log.warning("%s: se acabó el tiempo en la categoría %d/%d", self.id, i, len(hojas))
                    self.completo = False
                    return
                for fqs, primera, total in self._particiones(f"C:{ruta}"):
                    yield from self._productos(primera)
                    if total is None:   # sin encabezado: paginar hasta vaciar
                        desde = POR_PAGINA
                        while len(primera) == POR_PAGINA and desde < TOPE_VTEX:
                            primera, _ = self._pagina(fqs, desde)
                            if not primera:
                                break
                            yield from self._productos(primera)
                            desde += POR_PAGINA
                        continue
                    futuros = [pool.submit(self._pagina, fqs, d)
                               for d in range(POR_PAGINA, min(total, TOPE_VTEX), POR_PAGINA)]
                    if total > TOPE_VTEX:
                        # VTEX no deja pasar de 2.500: se leen además los 2.500 más caros
                        log.warning("%s: %s tiene %d productos sin poder partirse; se leen hasta %d",
                                    self.id, " ".join(fqs), total, min(total, 2 * TOPE_VTEX))
                        futuros += [pool.submit(self._pagina, fqs, d, "OrderByPriceDESC")
                                    for d in range(0, min(total - TOPE_VTEX, TOPE_VTEX), POR_PAGINA)]
                    for fut in as_completed(futuros):
                        datos, _ = fut.result()
                        if datos is None:
                            self.completo = False
                            continue
                        yield from self._productos(datos)
                if i % 25 == 0:
                    log.info("%s: %d/%d categorías, %d productos", self.id, i, len(hojas),
                             self.almacen.contadores["vistos"])

    def _productos(self, lista):
        for prod in lista or []:
            yield from convertir(prod, self.id)
