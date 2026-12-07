import gzip
import json
import shutil
import sys
import time
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from rastreador import Producto, alertas, publicar as pub                     # noqa: E402
from rastreador.adaptadores.sitemap import Sitemap                            # noqa: E402
from rastreador.adaptadores.vtex import Vtex                                  # noqa: E402
from rastreador.almacen import Almacen                                        # noqa: E402
from rastreador.extraer import extraer_producto, parse_precio                 # noqa: E402
from tests.falsos import ClienteFalso, pagina_falabella, pagina_jsonld       # noqa: E402


# ---------------- extracción ----------------
@pytest.mark.parametrize("entrada,esperado", [
    ("$ 1.299.900", 1299900), ("1299900.00", 1299900), ("1,299,900", 1299900),
    (1299900, 1299900), ("$4.450", 4450), ("8202.5", 8202.5), ("1.299.900,50", 1299900.5),
    (["$ 349.900"], 349900), ("", None), (None, None), (0, None),
])
def test_parse_precio(entrada, esperado):
    assert parse_precio(entrada) == esperado


def test_jsonld():
    r = extraer_producto(pagina_jsonld("Freidora Kalley 4L", 249900, "770123"))
    assert r["precio"] == 249900 and r["sku"] == "770123" and r["marca"] == "Kalley"
    assert r["disponible"] is True


def test_jsonld_grafo_y_agregado():
    datos = {"@graph": [{"@type": "WebPage"}, {"@type": ["Product"], "name": "TV",
             "offers": {"@type": "AggregateOffer", "lowPrice": 1599900, "highPrice": 2599900,
                        "availability": "OutOfStock"}}]}
    html = f'<script type="application/ld+json">{json.dumps(datos)}</script>'
    r = extraer_producto(html)
    assert r["precio"] == 1599900 and r["precio_lista"] == 2599900 and r["disponible"] is False


def test_falabella_ignora_precio_cmr():
    url = "https://www.falabella.com.co/falabella-co/product/111/audifonos/222"
    r = extraer_producto(pagina_falabella("Audífonos Sony", 349900, 999900, "222"), url)
    assert r["precio"] == 349900 and r["precio_lista"] == 999900 and r["sku"] == "222"


def test_meta():
    html = '<meta property="product:price:amount" content="52900"><title>Arroz 5kg</title>'
    r = extraer_producto(html)
    assert r["precio"] == 52900 and r["nombre"] == "Arroz 5kg"


def test_pagina_sin_precio():
    assert extraer_producto("<html><title>Nada</title></html>") is None


# ---------------- almacén ----------------
def test_almacen_registra_cambios(tmp_path):
    a = Almacen(tmp_path / "t.db")
    assert a.registrar(Producto("t:1", "A", 1000)) == "nuevo"
    assert a.registrar(Producto("t:1", "A", 1000)) is None          # duplicado en la misma ejecución
    a.cerrar(1, True)
    a = Almacen(tmp_path / "t.db"); a.fecha = "2099-01-01T00:00:00Z"
    assert a.registrar(Producto("t:1", "A", 800)) == "baja"
    a.cerrar(1, True)
    a = Almacen(tmp_path / "t.db"); a.fecha = "2099-01-02T00:00:00Z"
    assert a.registrar(Producto("t:1", "A", 800)) is None            # sin cambio
    a.con.commit()
    fila = a.con.execute("SELECT precio_min, precio_max, ultimo_cambio FROM productos").fetchone()
    assert tuple(fila) == (800, 1000, "2099-01-01T00:00:00Z")
    cambios = a.con.execute("SELECT tipo, minimo_historico FROM cambios ORDER BY fecha").fetchall()
    assert [tuple(c) for c in cambios] == [("nuevo", 0), ("baja", 1)]


# ---------------- VTEX ----------------
def catalogo():
    return {
        "C:/1/10/": [(f"d{i}", f"Arroz marca {i} 500 g", 2000 + i * 37) for i in range(130)],
        # más de 2.500: obliga a partir por rangos de precio
        "C:/1/11/": [(f"e{i}", f"Freidora de aire modelo {i}", 50_000 + i * 997) for i in range(3200)],
    }


def test_vtex_recorre_todo_y_parte_por_precio(tmp_path):
    cat = catalogo()
    cli = ClienteFalso(cat, {})
    a = Almacen(tmp_path / "v.db")
    v = Vtex({"id": "vt", "url": "https://tienda.test"}, cli, a, time.monotonic() + 60, hilos=4)
    for p in v.recorrer():
        a.registrar(p)
    assert a.contadores["vistos"] == 130 + 3200
    assert v.completo
    assert any("P%3A" in u or "P:" in u for u in cli.urls), "debió partir por precio"


def test_vtex_categoria_que_ignora_filtro_de_precio(tmp_path):
    cat = {"C:/1/10/": [], "C:/1/11/": [(f"e{i}", f"Producto {i}", 1000 + i) for i in range(4000)]}
    cli = ClienteFalso(cat, {})
    cli.ignora_precio.add("C:/1/11/")
    a = Almacen(tmp_path / "v.db")
    v = Vtex({"id": "vt", "url": "https://tienda.test"}, cli, a, time.monotonic() + 60, hilos=4)
    for p in v.recorrer():
        a.registrar(p)
    assert a.contadores["vistos"] == 4000          # 2.500 más baratos + 1.500 más caros
    assert sum("P:" in u for u in cli.urls) == 2   # no se insiste en partir


# ---------------- Sitemap ----------------
def test_sitemap_por_tandas(tmp_path):
    base = "https://alk.test"
    urls = [f"{base}/producto-{i}/p/{i}" for i in range(25)]
    paginas = {
        f"{base}/robots.txt": f"User-agent: *\nSitemap: {base}/sitemap.xml\n",
        f"{base}/sitemap.xml": f'<sitemapindex><sitemap><loc>{base}/sm-productos.xml</loc></sitemap>'
                               f'<sitemap><loc>{base}/sm-contenidos.xml</loc></sitemap></sitemapindex>',
        f"{base}/sm-productos.xml": "<urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in urls)
                                    + f"<url><loc>{base}/categoria/c/x</loc></url></urlset>",
        f"{base}/sm-contenidos.xml": "<urlset></urlset>",
    }
    for i, u in enumerate(urls):
        paginas[u] = pagina_jsonld(f"TV {i}", 1_000_000 + i, str(i))
    cli = ClienteFalso({}, paginas)
    cfg = {"id": "alk", "url": base, "patron_url": "/p/", "filtro_sitemap": "productos",
           "paginas_por_ejecucion": 10}
    vig = f"{base}/producto-24/p/24"
    a = Almacen(tmp_path / "s.db")
    s = Sitemap(cfg, cli, a, time.monotonic() + 60, hilos=3, urls_vigiladas=[vig])
    vistos = {p.id for p in s.recorrer()}
    assert len(vistos) == 11 and "alk:24" in vistos               # 10 de la tanda + el vigilado
    assert not any("sm-contenidos" in u for u in cli.urls)        # filtro_sitemap respetado
    assert a.total_urls() == 25                                    # la categoría no entra
    a.con.commit()
    s2 = Sitemap(cfg, cli, a, time.monotonic() + 60, hilos=3)
    vistos2 = {p.id for p in s2.recorrer()}
    assert vistos.isdisjoint(vistos2 - {"alk:24"})                 # la segunda tanda sigue donde iba


# ---------------- flujo completo: dos ejecuciones + publicación + correo ----------------
def test_flujo_completo(tmp_path, monkeypatch):
    monkeypatch.delenv("SMTP_USUARIO", raising=False)
    cat = catalogo()
    datos = tmp_path / "datos"; datos.mkdir()
    sitio = tmp_path / "sitio"; (sitio / "bd").mkdir(parents=True)

    def correr(fecha):
        cli = ClienteFalso(cat, {})
        a = Almacen(datos / "exito.db"); a.fecha = fecha
        v = Vtex({"id": "exito", "url": "https://tienda.test"}, cli, a, time.monotonic() + 60)
        for p in v.recorrer():
            a.registrar(p)
        a.cerrar(5, v.completo)
        with open(datos / "exito.db", "rb") as f, gzip.open(sitio / "bd" / "exito.db.gz", "wb") as g:
            shutil.copyfileobj(f, g)

    hace = lambda h: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - h * 3600))
    correr(hace(30))
    # cambios de precio para la segunda ejecución
    cat["C:/1/10/"][3] = ("d3", "Arroz marca 3 500 g", 1000)          # -53 %
    cat["C:/1/10/"][4] = ("d4", "Arroz marca 4 500 g", 2148 - 100)    # -4.6 % (bajo el umbral)
    cat["C:/1/10/"][5] = ("d5", "Arroz marca 5 500 g", 9000)          # sube
    cat["C:/1/11/"][7] = ("e7", "Freidora de aire modelo 7", 40_000)  # vigilada, bajo objetivo
    cat["C:/1/11/"][9] = ("e9", "Freidora de aire modelo 9", 1_000)   # -98 %: se ignora (error probable)
    correr(hace(2))

    cfg = {"tiendas": [{"id": "exito", "nombre": "Éxito"}],
           "alertas": {"umbral_porcentaje": 10, "umbral_pesos": 500, "ignorar_bajadas_mayores_a": 85},
           "vigilados": [{"nombre": "Freidora", "palabras": ["FREIDORA", "aire"], "precio_objetivo": 45000}]}
    (sitio / "estado.json").write_text(json.dumps({"ultimo_correo": hace(5)}))
    res = pub.publicar(sitio, cfg, plantilla=RAIZ / "docs" / "index.html", enviar=False)

    gen_ids = [b["id"] for b in res["generales"]]
    assert "exito:d3" in gen_ids and "exito:e7" in gen_ids
    assert "exito:d4" not in gen_ids and "exito:d5" not in gen_ids and "exito:e9" not in gen_ids
    vig = {v["id"]: v for v in res["vigiladas"]}
    assert set(vig) == {"exito:e7", "exito:e9"}
    assert vig["exito:e7"]["llego"] and not vig["exito:e7"]["sospechosa"]
    assert vig["exito:e9"]["sospechosa"]          # -98 %: se avisa pero marcada como posible error
    assert "llegaron a tu precio objetivo" in res["asunto"]
    assert "Freidora de aire modelo 7" in res["html"]
    (tmp_path / "correo.html").write_text(res["html"], "utf-8")

    bajadas = json.loads((sitio / "datos" / "bajadas.json").read_text("utf-8"))
    assert {b["id"] for b in bajadas} >= {"d3", "e7"}
    resumen = json.loads((sitio / "datos" / "resumen.json").read_text("utf-8"))
    assert resumen["tiendas"][0]["productos"] == 3330
    assert resumen["tiendas"][0]["partes"] == 1
    idx = json.loads((sitio / "datos" / "indice" / "exito" / "0.json").read_text("utf-8"))
    fila = next(f for f in idx if f[0] == "d3")
    assert fila[2:5] == [1000, 1000, 2111]
    hist = json.loads((sitio / "datos" / "historial" / "exito" / f"{fila[6]}.json").read_text("utf-8"))
    assert [p[1] for p in hist["d3"]["h"]] == [2111, 1000]
    assert hist["d3"]["u"] == "https://tienda.test/d3/p"
    assert (sitio / "index.html").exists()
    assert json.loads((sitio / "estado.json").read_text())["ultimo_correo"] > hace(1)


def test_coincidencia_sin_tildes():
    b = {"tienda": "exito", "url": "https://x/p", "nombre": "Freidora de Aire Óster 4L"}
    assert alertas.coincide({"palabras": ["oster", "freidora"]}, b)
    assert not alertas.coincide({"palabras": ["oster"], "tiendas": ["d1"]}, b)
    assert alertas.coincide({"url": "https://x/p?utm=1"}, b)


# ---------------- comunidades (Telegram) ----------------
def _post(canal, n, texto_html, hora="2026-12-06T20:12:01+00:00"):
    return (f'<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message '
            f'js-widget_message" data-post="{canal}/{n}" data-view="x">'
            f'<a class="tgme_widget_message_photo_wrap" style="width:800px;background-image:url(\'https://cdn4.telesco.pe/file/{n}.jpg\')"></a>'
            f'<div class="tgme_widget_message_text js-message_text" dir="auto">{texto_html}</div>'
            f'<div class="tgme_widget_message_footer"><a class="tgme_widget_message_date" href="https://t.me/{canal}/{n}">'
            f'<time datetime="{hora}" class="time">20:12</time></a></div></div></div>')


def test_parsear_telegram():
    from rastreador.comunidades import parsear
    html = (_post("cajitatech", 87050, '<i class="emoji">🖥</i> <a href="?q=%23Monitor">#Monitor</a><br/>'
                  '<b>💰 $207 USD</b> - Monitor Samsung 27&quot; ViewFinity S7 4K<br/>'
                  '🛍 Aplicar <b>BANCOLMARTES</b> para obtener el descuento<br/>Oferta ➡ '
                  '<a href="https://pccajita.link/aqa1la" target="_blank">https://pccajita.link/aqa1la</a>')
            + _post("ofertu", 8440, 'kit de Pilates para entrenamientos<br/><br/>💰 $ 30.818<br/>¡Envío Prime!<br/>'
                    '<a href="https://joylink.io/amazon/pilates">Ir a oferta</a>'))
    a, b = parsear(html, "x")
    assert a["id"] == "cajitatech/87050" and a["numero"] == 87050
    assert (a["precio"], a["moneda"], a["cupon"]) == (207, "USD", "BANCOLMARTES")
    assert a["enlace"] == "https://pccajita.link/aqa1la" and "Samsung" in a["titulo"]
    assert a["fecha"] == "2026-12-06T20:12:01Z" and a["imagen"].endswith("87050.jpg")
    assert (b["precio"], b["moneda"], b["cupon"]) == (30818, "COP", "")
    assert b["titulo"].startswith("kit de Pilates")


def test_comunidades_avisa_solo_lo_nuevo_y_coincidente(tmp_path):
    from rastreador.comunidades import Comunidades, exportar
    pag1 = _post("c", 10, "Freidora de aire Oster 5L<br/>$ 249.900") + _post("c", 11, "Taladro Bosch<br/>$ 199.000")
    cli = ClienteFalso({}, {"https://t.me/s/c": pag1})
    ruta = tmp_path / "_comunidades.db.gz"
    com = Comunidades(ruta, cli)
    com.leer_canal("Comunidad", "c")
    coinciden, todas = com.pendientes([], ["freidora aire"])
    assert coinciden == [] and todas == []       # primera vez: línea base, sin avisos
    com.cerrar()
    pag2 = pag1 + _post("c", 12, "AIR FRYER Kalley 4L<br/>💰 $ 179.900") + _post("c", 13, "Celular Xiaomi<br/>$ 599.000")
    cli = ClienteFalso({}, {"https://t.me/s/c": pag2})
    com = Comunidades(ruta, cli)
    assert com.leer_canal("Comunidad", "c") == 2
    vig = [{"nombre": "Air fryer", "palabras": ["air", "fryer"]}]
    coinciden, todas = com.pendientes(vig, ["freidora aire"])
    assert [c["id"] for c in coinciden] == ["c/12"] and coinciden[0]["motivo"] == "Air fryer"
    assert len(todas) == 2
    com.marcar_avisadas(todas)
    assert com.pendientes(vig, [])[1] == []
    com.cerrar()
    destino = tmp_path / "comunidades.json"
    exportar(ruta, destino, dias=10000)
    datos = json.loads(destino.read_text("utf-8"))
    assert {d["id"] for d in datos} == {"c/10", "c/11", "c/12", "c/13"}


def test_titulo_y_cupon_minuscula():
    from rastreador.comunidades import parsear
    html = _post("c", 1, '#Calzado<br/><br/>💰$147970 COP - Tenis adidas Duramo 🛍<br/><br/>Aplicar natilla para obtener el descuento')
    html += _post("c", 2, 'App Samsung A57<br/>Aplicar *SPOWER y VISA* para obtener el descuento')
    a, b = parsear(html, "c")
    assert a["titulo"].startswith("Tenis adidas Duramo") and a["cupon"] == "natilla" and a["precio"] == 147970
    assert b["cupon"] == "SPOWER"


def test_resumen_incluye_comunidades(tmp_path, monkeypatch):
    from rastreador.comunidades import Comunidades
    monkeypatch.delenv("SMTP_USUARIO", raising=False)
    sitio = tmp_path / "sitio"; (sitio / "bd").mkdir(parents=True)
    ruta = sitio / "bd" / "_comunidades.db.gz"
    com = Comunidades(ruta, ClienteFalso({}, {"https://t.me/s/c": _post("c", 1, "Viejo<br/>$ 1.000")}))
    com.leer_canal("Comunidad", "c"); com.cerrar()
    com = Comunidades(ruta, ClienteFalso({}, {"https://t.me/s/c": _post("c", 2, "Monitor LG 27<br/>$ 599.900<br/>Aplicar LGNAV")
                                              + _post("c", 1, "Viejo<br/>$ 1.000")}))
    com.leer_canal("Comunidad", "c"); com.cerrar()
    hace = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))
    (sitio / "estado.json").write_text(json.dumps({"ultimo_correo": hace}))
    res = pub.publicar(sitio, {"tiendas": []}, enviar=False)
    assert len(res["comunidades"]) == 2          # todo lo guardado después del último correo
    assert "Monitor LG 27" in res["html"] and "LGNAV" in res["html"]
    assert "ofertas nuevas en comunidades" in res["asunto"]
    assert json.loads((sitio / "datos" / "comunidades.json").read_text("utf-8"))


# ---------------- verificación de descuentos ----------------
def _fila(precio, lista=None, vendedor="Olimpica"):
    return {"precio": precio, "precio_lista": lista, "vendedor": vendedor}


def test_descuento_real_inflado_y_observacion():
    from datetime import datetime, timedelta, timezone
    from rastreador.verificar import analizar_producto
    ahora = datetime(2026, 12, 20, tzinfo=timezone.utc)
    f = lambda d: (ahora - timedelta(days=d)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # 40 días a 100.000, baja hace 1 día a 80.000 -> real 20 %
    r = analizar_producto(_fila(80000, 150000), [(f(40), "nuevo", 100000), (f(1), "baja", 80000)], ahora, {})
    assert r["veredicto"] == "real" and abs(r["real"] - 0.2) < 1e-9 and r["minimo"]
    assert abs(r["anunciado"] - 80000 / 150000 * 0 - (150000 - 80000) / 150000) < 1e-9
    # subió de 80.000 a 120.000 hace 10 días y "baja" a 80.000: inflado
    r = analizar_producto(_fila(80000), [(f(60), "nuevo", 80000), (f(10), "sube", 120000), (f(1), "baja", 80000)], ahora, {})
    assert r["veredicto"] == "inflado" and r["inflado"]["precio_antes_de_subir"] == 80000
    # mediana ponderada: 25 días a 100.000 y 5 días a 150.000 -> referencia 100.000
    r = analizar_producto(_fila(90000), [(f(31), "nuevo", 100000), (f(6), "sube", 150000), (f(1), "baja", 90000)], ahora, {})
    assert r["referencia"] == 100000 and r["veredicto"] == "real"
    # solo 2 días de historial: en observación
    r = analizar_producto(_fila(50000), [(f(2), "nuevo", 100000), (f(1), "baja", 50000)], ahora, {})
    assert r["veredicto"] == "observacion"
    # bajó solo 5 %: no sale
    assert analizar_producto(_fila(95000), [(f(40), "nuevo", 100000), (f(1), "baja", 95000)], ahora, {}) is None
    # el precio actual viene de una subida: no sale
    assert analizar_producto(_fila(120000), [(f(40), "nuevo", 100000), (f(1), "sube", 120000)], ahora, {}) is None


def test_vendedor_propio_y_vtex_prefiere_vendedor_por_defecto():
    from rastreador.adaptadores.vtex import convertir
    from rastreador.verificar import es_vendedor_propio
    assert es_vendedor_propio("Cencosud - Colombia", ["Jumbo", "Cencosud"])
    assert es_vendedor_propio("", ["Alkosto"])
    assert not es_vendedor_propio("celucambio", ["Carulla", "Exito"])
    prod = {"productName": "iPhone", "link": "https://x/p", "items": [{"itemId": "1", "sellers": [
        {"sellerName": "celucambio", "sellerDefault": False, "commertialOffer": {"Price": 399900, "AvailableQuantity": 3}},
        {"sellerName": "Carulla", "sellerDefault": True, "commertialOffer": {"Price": 2359900, "AvailableQuantity": 3}}]}]}
    p = next(convertir(prod, "carulla"))
    assert p.precio == 2359900 and p.vendedor == "Carulla"


def test_sitio_publico_genera_paginas(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from rastreador import sitio
    monkeypatch.setenv("GITHUB_REPOSITORY", "ana/rastreador")
    ahora = datetime.now(timezone.utc)
    f = lambda d: (ahora - timedelta(days=d)).strftime("%Y-%m-%dT%H:%M")
    base = {"tienda": "olimpica", "tienda_nombre": "Olímpica", "marca": "Oster", "categoria": "Cocina",
            "url": "https://www.olimpica.com/freidora/p", "imagen": "https://img/x.jpg", "vendedor": "Olimpica",
            "precio_lista": 300000, "anunciado": 0.4, "minimo": True, "observado_dias": 40, "ahorro": 50000,
            "inflado": None}
    real = dict(base, id="1", slug="olimpica-1", nombre="Freidora <Oster> 5L", precio=180000, referencia=230000,
                real=50000 / 230000, veredicto="real", fecha_bajada=f(1) + ":00Z",
                historial=[[f(40), 230000], [f(1), 180000]])
    infl = dict(base, id="2", slug="olimpica-2", nombre="Licuadora", precio=100000, referencia=140000, real=0.28,
                veredicto="inflado", fecha_bajada=f(1) + ":00Z", minimo=False,
                inflado={"fecha_subida": f(8) + ":00Z", "precio_antes_de_subir": 100000, "precio_inflado": 140000},
                historial=[[f(40), 100000], [f(8), 140000], [f(1), 100000]])
    st = {"id": "olimpica", "nombre": "Olímpica", "url": "https://www.olimpica.com", "seguidos": 52222, "bajadas7": 1200,
          "subidas7": 900, "con_antes": 5000, "antes_maduros": 400, "antes_respaldados": 300, "ultima": "", "completo": True}
    stats = {"productos": 576571, "tiendas": 8, "generado": ahora.strftime("%Y-%m-%dT%H:%M:%SZ"), "dias_historial": 40,
             "por_tienda": {"olimpica": st}}
    res = sitio.generar([real, infl], stats, {"afiliados": {"olimpica": "https://afil.test/?u={url}"}}, tmp_path)
    portada = (tmp_path / "index.html").read_text("utf-8")
    assert "Freidora &lt;Oster&gt; 5L" in portada and "<Oster>" not in portada
    assert "576.571 productos" in portada and "Esto es cuento" in portada
    pag = (tmp_path / "oferta" / "olimpica-1.html").read_text("utf-8")
    assert "https://afil.test/?u=https%3A%2F%2Fwww.olimpica.com%2Ffreidora%2Fp" in pag
    assert 'rel="nofollow sponsored noopener"' in pag and "og:image" in pag and "wa.me" in pag
    assert "22 %" in pag and "<svg" in pag
    assert "https://ana.github.io/rastreador/oferta/olimpica-1.html" in (tmp_path / "sitemap.xml").read_text()
    assert (tmp_path / "oferta" / "olimpica-2.html").exists() and res["base"] == "https://ana.github.io/rastreador/"
    tiendas = (tmp_path / "tiendas.html").read_text("utf-8")
    assert "Olímpica" in tiendas and "52.222" in tiendas and "75 %" in tiendas and "tienda/olimpica.html" in tiendas
    pag_t = (tmp_path / "tienda" / "olimpica.html").read_text("utf-8")
    assert "Rebajas en Olímpica" in pag_t and "../oferta/olimpica-1.html" in pag_t and "Cuentos en Olímpica" in pag_t
    assert "1.200" in pag_t
    assert "tienda/olimpica.html" in (tmp_path / "sitemap.xml").read_text()


def test_ml_token_cifrado(tmp_path, monkeypatch):
    from rastreador import mlauth
    monkeypatch.setenv("ML_CLIENT_SECRET", "secreto-de-prueba")
    ruta = tmp_path / "_ml_token.enc"
    mlauth.guardar(ruta, {"refresh_token": "TG-abc"})
    assert b"TG-abc" not in ruta.read_bytes()
    assert mlauth.cargar(ruta) == {"refresh_token": "TG-abc"}
    monkeypatch.setenv("ML_CLIENT_SECRET", "otro")
    assert mlauth.cargar(ruta) is None
