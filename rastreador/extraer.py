"""Extrae nombre y precio de una página de producto (HTML).

Estrategias, en orden:
  1. Datos estructurados JSON-LD (schema.org/Product) — los usan la mayoría de tiendas.
  2. __NEXT_DATA__ de Falabella / Homecenter.
  3. Etiquetas meta (product:price:amount, itemprop="price").
"""

import html as htmlmod
import json
import re

RE_JSONLD = re.compile(
    r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.S | re.I)
RE_NEXT = re.compile(r'<script[^>]*id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', re.S | re.I)
RE_META_PRECIO = [
    re.compile(r'<meta[^>]+(?:property|name)=["\'](?:product|og):price:amount["\'][^>]*content=["\']([^"\']+)', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\'](?:product|og):price:amount', re.I),
    re.compile(r'itemprop=["\']price["\'][^>]*content=["\']([^"\']+)', re.I),
    re.compile(r'content=["\']([^"\']+)["\'][^>]*itemprop=["\']price["\']', re.I),
]
RE_TITULO = [
    re.compile(r'<meta[^>]+property=["\']og:title["\'][^>]*content=["\']([^"\']+)', re.I),
    re.compile(r'<title[^>]*>(.*?)</title>', re.S | re.I),
]


def parse_precio(valor):
    """Convierte '$ 1.299.900', '1299900.00', '1,299,900' o 1299900 en float."""
    if valor is None or isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        return float(valor) if valor > 0 else None
    if isinstance(valor, list):
        valor = valor[0] if valor else None
        return parse_precio(valor)
    s = re.sub(r"[^\d.,]", "", str(valor))
    if not s or not re.search(r"\d", s):
        return None
    if "." in s and "," in s:
        if s.rfind(",") > s.rfind("."):     # 1.299.900,50
            s = s.replace(".", "").replace(",", ".")
        else:                                # 1,299,900.50
            s = s.replace(",", "")
    elif "." in s:
        if re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
            s = s.replace(".", "")           # 1.299.900 (miles)
    elif "," in s:
        if re.fullmatch(r"\d{1,3}(,\d{3})+", s):
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    try:
        v = float(s)
    except ValueError:
        return None
    return v if v > 0 else None


def _tipos(obj):
    t = obj.get("@type", "")
    return [x.lower() for x in (t if isinstance(t, list) else [t]) if isinstance(x, str)]


def _recorrer(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _recorrer(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _recorrer(v)


def _texto(v):
    if isinstance(v, dict):
        return _texto(v.get("name") or v.get("@id") or "")
    if isinstance(v, list):
        return _texto(v[0]) if v else ""
    return htmlmod.unescape(str(v or "")).strip()


def desde_jsonld(html):
    for bloque in RE_JSONLD.findall(html):
        bloque = bloque.strip()
        if bloque.startswith("<!--"):
            bloque = bloque.strip("<!->").strip()
        try:
            datos = json.loads(bloque)
        except ValueError:
            try:
                datos = json.loads(htmlmod.unescape(bloque))
            except ValueError:
                continue
        for obj in _recorrer(datos):
            if "product" not in _tipos(obj) and "productgroup" not in _tipos(obj):
                continue
            ofertas = obj.get("offers")
            if ofertas is None and isinstance(obj.get("hasVariant"), list):
                ofertas = [v.get("offers") for v in obj["hasVariant"] if isinstance(v, dict)]
            precios, disponible, lista = [], None, None
            for of in _recorrer(ofertas):
                if not isinstance(of, dict):
                    continue
                tp = _tipos(of)
                if "aggregateoffer" in tp:
                    p = parse_precio(of.get("lowPrice") or of.get("price"))
                    lista = parse_precio(of.get("highPrice")) or lista
                else:
                    p = parse_precio(of.get("price"))
                    if p is None and isinstance(of.get("priceSpecification"), dict):
                        p = parse_precio(of["priceSpecification"].get("price"))
                if p:
                    precios.append(p)
                disp = str(of.get("availability", ""))
                if disp:
                    en_stock = "instock" in disp.lower() or "limitedavailability" in disp.lower()
                    disponible = en_stock if disponible is None else (disponible or en_stock)
            if not precios:
                continue
            imagen = obj.get("image")
            if isinstance(imagen, list):
                imagen = imagen[0] if imagen else ""
            if isinstance(imagen, dict):
                imagen = imagen.get("url", "")
            return {
                "nombre": _texto(obj.get("name")),
                "precio": min(precios),
                "precio_lista": lista,
                "sku": _texto(obj.get("sku") or obj.get("productID") or obj.get("gtin13") or obj.get("mpn") or ""),
                "marca": _texto(obj.get("brand")),
                "imagen": str(imagen or ""),
                "disponible": True if disponible is None else disponible,
            }
    return None


def desde_next_data(html, url=""):
    """Falabella / Homecenter: props.pageProps.productData."""
    m = RE_NEXT.search(html)
    if not m:
        return None
    try:
        datos = json.loads(m.group(1))
    except ValueError:
        return None
    pd = (((datos.get("props") or {}).get("pageProps") or {}).get("productData")) or None
    if not isinstance(pd, dict):
        return None
    variantes = pd.get("variants") or []
    if not variantes:
        return None
    # La URL de Falabella termina en /<id producto>/<id variante>
    id_url = url.rstrip("/").split("/")[-1].split("?")[0] if url else ""
    var = next((v for v in variantes if str(v.get("id")) == id_url), variantes[0])
    precios, normal = [], None
    for pr in var.get("prices") or []:
        valor = parse_precio(pr.get("price"))
        if not valor:
            continue
        tipo = str(pr.get("type", "")).lower()
        if tipo == "normalprice":
            normal = valor
        if "cmr" in tipo:          # precio exclusivo con tarjeta CMR: no es el precio general
            continue
        precios.append(valor)
    if not precios:
        return None
    imagen = ""
    medios = var.get("medias") or []
    if medios and isinstance(medios[0], dict):
        imagen = medios[0].get("url", "")
    return {
        "nombre": _texto(var.get("name") or pd.get("name")),
        "precio": min(precios),
        "precio_lista": normal,
        "sku": str(var.get("id") or pd.get("id") or ""),
        "marca": _texto(pd.get("brandName") or ""),
        "imagen": imagen,
        "disponible": bool(var.get("isPurchaseable", True)),
    }


def desde_meta(html):
    precio = None
    for rx in RE_META_PRECIO:
        m = rx.search(html)
        if m:
            precio = parse_precio(m.group(1))
            if precio:
                break
    if not precio:
        return None
    return {"nombre": titulo(html), "precio": precio, "precio_lista": None, "sku": "",
            "marca": "", "imagen": "", "disponible": True}


def titulo(html):
    for rx in RE_TITULO:
        m = rx.search(html)
        if m:
            return htmlmod.unescape(re.sub(r"\s+", " ", m.group(1))).strip()
    return ""


def extraer_producto(html, url=""):
    if not html:
        return None
    for fn in (lambda h: desde_next_data(h, url), desde_jsonld, desde_meta):
        try:
            r = fn(html)
        except Exception:   # una página rara no debe tumbar el rastreo
            r = None
        if r and r.get("precio"):
            if not r.get("nombre"):
                r["nombre"] = titulo(html)
            return r
    return None
