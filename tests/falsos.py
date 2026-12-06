"""Tiendas simuladas para probar sin internet."""

import json
import re
from urllib.parse import parse_qs, unquote, urlparse


class Resp:
    def __init__(self, status=200, headers=None, cuerpo=""):
        self.status_code = status
        self.headers = headers or {}
        self.text = cuerpo


class ClienteFalso:
    """Simula una tienda VTEX y una tienda con sitemap."""

    def __init__(self, precios_vtex, paginas_html, factor=1.0):
        self.precios_vtex = precios_vtex          # {categoria: [(sku, nombre, precio), ...]}
        self.paginas = paginas_html               # {url: html}
        self.factor = factor
        self.peticiones = 0
        self.fallos = 0
        self.s = None
        self.urls = []
        self.ignora_precio = set()

    # ---- VTEX ----
    def json(self, url, **kw):
        self.peticiones += 1
        self.urls.append(url)
        if "/category/tree/" in url:
            return ([{"id": 1, "name": "Mercado", "children": [
                {"id": 10, "name": "Despensa", "children": []},
                {"id": 11, "name": "Electro", "children": []}]}], Resp())
        q = parse_qs(urlparse(url).query)
        fqs = [unquote(f) for f in q.get("fq", [])]
        cat = next(f for f in fqs if f.startswith("C:"))
        prods = self.precios_vtex.get(cat, [])
        rango = next((f for f in fqs if f.startswith("P:")), None)
        if rango and cat not in self.ignora_precio:
            lo, hi = map(float, re.findall(r"[\d.]+", rango))
            prods = [p for p in prods if lo <= p[2] * self.factor <= hi]
        prods = sorted(prods, key=lambda p: p[2], reverse="DESC" in q.get("O", [""])[0])
        d, h = int(q["_from"][0]), int(q["_to"][0])
        if d >= 2500:
            return None, Resp(400)
        pagina = prods[d:h + 1]
        datos = [{
            "productId": sku, "productName": nombre, "brand": "Marca", "link": f"https://tienda.test/{sku}/p",
            "categories": ["/Mercado/Despensa/"],
            "items": [{"itemId": sku, "name": nombre, "images": [{"imageUrl": "https://img.test/x.jpg"}],
                       "sellers": [{"sellerName": "Tienda", "commertialOffer": {
                           "Price": round(precio * self.factor), "ListPrice": precio * 1.2,
                           "AvailableQuantity": 10, "IsAvailable": True}}]}],
        } for sku, nombre, precio in pagina]
        return datos, Resp(206, {"resources": f"{d}-{h}/{len(prods)}"})

    # ---- HTML ----
    def texto(self, url, **kw):
        self.peticiones += 1
        self.urls.append(url)
        return self.paginas.get(url)


def pagina_jsonld(nombre, precio, sku):
    datos = {"@context": "https://schema.org", "@type": "Product", "name": nombre, "sku": sku,
             "brand": {"@type": "Brand", "name": "Kalley"},
             "offers": {"@type": "Offer", "price": f"{precio:.2f}", "priceCurrency": "COP",
                        "availability": "https://schema.org/InStock"}}
    return f"<html><head><title>{nombre}</title><script type=\"application/ld+json\">{json.dumps(datos)}</script></head></html>"


def pagina_falabella(nombre, precio, normal, var_id):
    datos = {"props": {"pageProps": {"productData": {
        "id": "111", "name": nombre, "brandName": "SONY",
        "variants": [{"id": var_id, "name": nombre, "isPurchaseable": True,
                      "medias": [{"url": "https://media.test/1.jpg"}],
                      "prices": [{"type": "cmrPrice", "price": [f"{precio * 0.8:,.0f}".replace(",", ".")]},
                                 {"type": "internetPrice", "price": [f"{precio:,.0f}".replace(",", ".")]},
                                 {"type": "normalPrice", "price": [f"{normal:,.0f}".replace(",", ".")]}]}]}}}}
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(datos)}</script></html>'
