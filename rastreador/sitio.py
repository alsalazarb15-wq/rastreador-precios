"""Genera el sitio público de descuentos verificados (HTML estático para GitHub Pages)."""

import html
import json
import logging
import os
import shutil
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

log = logging.getLogger(__name__)
COL = timezone(timedelta(hours=-5))
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]
RAIZ_PROYECTO = Path(__file__).resolve().parent.parent

LOGO = ('<svg class="marca-sello" viewBox="0 0 32 32" aria-hidden="true">'
        '<path d="M3 6.5A3.5 3.5 0 0 1 6.5 3h10.1a3.5 3.5 0 0 1 2.5 1l9.4 9.4a3.5 3.5 0 0 1 0 5l-9.6 9.6a3.5 3.5 0 0 1-5 0L4 18.6'
        'a3.5 3.5 0 0 1-1-2.5Z" fill="#ffd23f"/><circle cx="9" cy="9" r="2.2" fill="#13233a"/>'
        '<path d="m11.5 17 3.6 3.6 6.6-7.2" fill="none" stroke="#13233a" stroke-width="2.8" '
        'stroke-linecap="round" stroke-linejoin="round"/></svg>')

e = html.escape


def pesos(v):
    return "$" + f"{v:,.0f}".replace(",", ".") if v is not None else ""


def pct(v):
    return f"{v * 100:.0f} %"


def fecha_larga(iso, con_hora=False):
    try:
        t = datetime.strptime(iso[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc).astimezone(COL)
    except (TypeError, ValueError):
        return iso or ""
    s = f"{t.day} de {MESES[t.month - 1]}"
    if con_hora:
        h = t.strftime("%I:%M").lstrip("0")
        s += f", {h} {'a. m.' if t.hour < 12 else 'p. m.'}"
    return s


def normalizar(t):
    t = unicodedata.normalize("NFKD", str(t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def url_segura(u):
    return u if isinstance(u, str) and u.startswith("https://") else ""


def enlace_tienda(o, cfg):
    plantilla = (cfg.get("afiliados") or {}).get(o["tienda"])
    u = url_segura(o["url"])
    if plantilla and u:
        return plantilla.replace("{url}", quote(u, safe=""))
    return u


def dias_texto(d):
    d = int(round(d))
    if d < 1:
        return "menos de un día"
    return "1 día" if d == 1 else f"{d} días"


def texto_veredicto(o):
    if o["veredicto"] == "real":
        return f"Rebaja de verdad: {pct(o['real'])} menos que su precio usual del último mes ({pesos(o['referencia'])})."
    if o["veredicto"] == "inflado":
        i = o["inflado"]
        return (f"Es cuento: subió de {pesos(i['precio_antes_de_subir'])} a {pesos(i['precio_inflado'])} "
                f"el {fecha_larga(i['fecha_subida'])} y ahora vuelve a {pesos(o['precio'])}.")
    return (f"Bajó {pct(o['real'])} frente a {pesos(o['referencia'])}. Lo seguimos hace "
            f"{dias_texto(o['observado_dias'])}: aún en observación.")


def explicacion(o):
    """Párrafo para la página de la oferta."""
    partes = []
    if o["veredicto"] == "real":
        partes.append(f"Durante los 30 días anteriores a esta rebaja, {e(o['tienda_nombre'])} lo tuvo casi siempre en "
                      f"<b>{pesos(o['referencia'])}</b>. Desde el {fecha_larga(o['fecha_bajada'])} cuesta "
                      f"<b>{pesos(o['precio'])}</b>: {pesos(o['ahorro'])} menos ({pct(o['real'])}).")
    elif o["veredicto"] == "inflado":
        i = o["inflado"]
        partes.append(f"El {fecha_larga(i['fecha_subida'])} el precio subió de {pesos(i['precio_antes_de_subir'])} a "
                      f"{pesos(i['precio_inflado'])}. La \"rebaja\" del {fecha_larga(o['fecha_bajada'])} lo deja en "
                      f"{pesos(o['precio'])}, prácticamente donde estaba antes de subir.")
    else:
        partes.append(f"Empezamos a seguir este producto hace {dias_texto(o['observado_dias'])}. En ese tiempo lo vimos en "
                      f"{pesos(o['referencia'])} y el {fecha_larga(o['fecha_bajada'])} bajó a {pesos(o['precio'])}. "
                      "Le daremos el sello de rebaja de verdad si el historial confirma que ese era su precio normal.")
    if o["minimo"]:
        partes.append("Es el precio más bajo que hemos registrado para este producto.")
    if o.get("anunciado") and o["precio_lista"]:
        dif = o["anunciado"] - o["real"]
        frase = (f"La tienda anuncia un precio anterior de {pesos(o['precio_lista'])} ({pct(o['anunciado'])} de descuento)")
        if dif > 0.10:
            frase += f", pero frente a lo que costaba de verdad el descuento es de {pct(o['real'])}."
        else:
            frase += "."
        partes.append(frase)
    return " ".join(partes)


def svg_grafico(o, ancho=640, alto=220):
    pts = [(datetime.strptime(f, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc), p) for f, p in o["historial"]]
    ahora = datetime.now(timezone.utc)
    if not pts:
        return ""
    t0, t1 = pts[0][0], max(ahora, pts[0][0] + timedelta(hours=12))
    vals = [p for _, p in pts] + [o["referencia"]]
    lo, hi = min(vals), max(vals)
    margen = (hi - lo) * 0.15 or hi * 0.1
    lo, hi = max(0, lo - margen), hi + margen
    izq, der, arr, aba = 8, 8, 30, 30

    def x(t):
        return izq + (t - t0).total_seconds() / (t1 - t0).total_seconds() * (ancho - izq - der)

    def y(v):
        return arr + (hi - v) / (hi - lo) * (alto - arr - aba)

    d = ""
    for i, (t, p) in enumerate(pts):
        d += f"M{x(t):.1f},{y(p):.1f}" if i == 0 else f"H{x(t):.1f}V{y(p):.1f}"
    d += f"H{x(ahora):.1f}"
    yr = y(o["referencia"])
    color = {"real": "#0e7a53", "inflado": "#c2362b"}.get(o["veredicto"], "#13233a")
    partes = [f'<svg viewBox="0 0 {ancho} {alto}" role="img" aria-label="Historial de precio: '
              f'hoy {pesos(o["precio"])}, precio usual {pesos(o["referencia"])}">',
              f'<line x1="{izq}" x2="{ancho - der}" y1="{yr:.1f}" y2="{yr:.1f}" stroke="#5b6b7f" '
              'stroke-dasharray="5 5" stroke-width="1.5"/>',
              f'<text x="{izq + 2}" y="{yr - 7:.1f}">precio usual {pesos(o["referencia"])}</text>',
              f'<path d="{d}" fill="none" stroke="{color}" stroke-width="3" stroke-linejoin="round"/>']
    for t, p in pts:
        partes.append(f'<circle cx="{x(t):.1f}" cy="{y(p):.1f}" r="4" fill="{color}"/>')
    ult_t, ult_p = pts[-1]
    partes.append(f'<circle cx="{x(ahora):.1f}" cy="{y(ult_p):.1f}" r="6.5" fill="#ffd23f" stroke="#13233a" stroke-width="2"/>')
    partes.append(f'<text x="{izq}" y="{alto - 6}">{e(fecha_larga(pts[0][0].strftime("%Y-%m-%dT%H:%M")))}</text>')
    partes.append(f'<text x="{ancho - der}" y="{alto - 6}" text-anchor="end">hoy</text>')
    partes.append("</svg>")
    return "".join(partes)


def pagina(cfg, titulo, descripcion, cuerpo, raiz, ruta, imagen="", extra_head=""):
    base = cfg["_base_url"]
    canonical = base + ruta
    nombre = cfg.get("nombre", "Descuento Real")
    redes = [(cfg.get(k), t) for k, t in (("telegram", "Telegram"), ("whatsapp", "WhatsApp"), ("instagram", "Instagram"))]
    redes_html = "".join(f'<a href="{e(u)}" rel="noopener">{t}</a>' for u, t in redes if url_segura(u or ""))
    og_img = f'<meta property="og:image" content="{e(imagen)}">' if url_segura(imagen) else ""
    contacto = cfg.get("contacto")
    return f"""<!DOCTYPE html>
<html lang="es-CO">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(titulo)}</title>
<meta name="description" content="{e(descripcion)}">
<link rel="canonical" href="{e(canonical)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{e(nombre)}">
<meta property="og:title" content="{e(titulo)}">
<meta property="og:description" content="{e(descripcion)}">
<meta property="og:url" content="{e(canonical)}">
{og_img}
<meta name="twitter:card" content="summary_large_image">
<meta name="theme-color" content="#13233a">
<link rel="icon" href="data:image/svg+xml,{quote(LOGO.replace('class="marca-sello" ', 'xmlns="http://www.w3.org/2000/svg" '))}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@62..125,400..800&display=swap" rel="stylesheet">
<link rel="stylesheet" href="{raiz}assets/estilo.css">
{extra_head}
</head>
<body>
<header class="cabecera">
  <div class="envoltura">
    <a class="marca" href="{raiz}index.html">{LOGO}{e(nombre)}</a>
    <nav aria-label="Principal">
      <a class="solo-escritorio" href="{raiz}index.html">Ofertas</a>
      <a href="{raiz}como-verificamos.html">Cómo verificamos</a>
      {('<a class="ocultable" href="' + e(cfg['telegram']) + '" rel="noopener">Canal</a>') if url_segura(cfg.get('telegram') or '') else ''}
    </nav>
  </div>
</header>
<main>
{cuerpo}
</main>
<footer class="pie">
  <div class="envoltura">
    <div class="pie-enlaces">
      <a href="{raiz}como-verificamos.html">Cómo verificamos</a>
      <a href="{raiz}aviso-legal.html">Aviso legal</a>
      {redes_html}
      {f'<a href="mailto:{e(contacto)}">{e(contacto)}</a>' if contacto else ''}
    </div>
    <p>{e(nombre)} no vende productos ni está vinculado a las tiendas. Los precios cambian: confírmalos en la tienda antes de comprar.</p>
    <p>Algunos enlaces pueden ser de afiliado: si compras, podemos recibir una comisión sin costo extra para ti. Eso nunca cambia el veredicto de una oferta.</p>
  </div>
</footer>
</body>
</html>
"""


def tarjeta(o, raiz):
    img = url_segura(o["imagen"])
    img_html = (f'<img class="oferta-img" src="{e(img)}" alt="" loading="lazy" referrerpolicy="no-referrer" '
                'onerror="this.style.visibility=\'hidden\'">') if img else ""
    minimo = '<span class="marca-min">Precio más bajo registrado</span>' if o["minimo"] else ""
    return (f'<a class="oferta" href="{raiz}oferta/{e(o["slug"])}.html" data-tienda="{e(o["tienda"])}" '
            f'data-v="{o["veredicto"]}" data-n="{e(normalizar(o["nombre"] + " " + o["marca"] + " " + o["categoria"]))}" '
            f'data-pct="{o["real"]:.4f}" data-ahorro="{o["ahorro"]:.0f}" data-fecha="{o["fecha_bajada"]}">'
            f'{img_html}<p class="oferta-tienda">{e(o["tienda_nombre"])}</p>'
            f'<p class="oferta-nombre">{e(o["nombre"])}</p>'
            f'<div class="oferta-precios"><span class="sticker sticker-mediano">{pesos(o["precio"])}</span>'
            f'<span class="antes"><s>{pesos(o["referencia"])}</s></span></div>'
            f'<div class="marcas">{minimo}</div>'
            f'<p class="veredicto v-{o["veredicto"]}">{e(texto_veredicto(o))}</p></a>')


SCRIPT_PORTADA = """
<script>
(() => {
  const norm = s => (s || "").toLowerCase().normalize("NFD").replace(/[\\u0300-\\u036f]/g, "");
  const tarjetas = [...document.querySelectorAll(".rejilla .oferta")];
  const rejilla = document.querySelector(".rejilla");
  const buscar = document.getElementById("buscar"), orden = document.getElementById("orden");
  const obs = document.getElementById("obs"), conteo = document.getElementById("conteo");
  const vacio = document.getElementById("vacio");
  let tienda = "";
  document.querySelectorAll(".chip").forEach(c => c.addEventListener("click", () => {
    document.querySelectorAll(".chip").forEach(x => x.setAttribute("aria-pressed", x === c));
    tienda = c.dataset.tienda; aplicar();
  }));
  function aplicar() {
    const pal = norm(buscar.value).split(/\\s+/).filter(Boolean);
    const k = orden.value;
    const val = t => k === "ahorro" ? +t.dataset.ahorro : k === "fecha" ? t.dataset.fecha : +t.dataset.pct;
    tarjetas.sort((a, b) => val(b) > val(a) ? 1 : val(b) < val(a) ? -1 : 0).forEach(t => rejilla.appendChild(t));
    let n = 0;
    tarjetas.forEach(t => {
      const ok = (!tienda || t.dataset.tienda === tienda) && (obs.checked || t.dataset.v === "real")
        && pal.every(w => t.dataset.n.includes(w));
      t.hidden = !ok; if (ok) n++;
    });
    conteo.textContent = n === 1 ? "1 oferta" : n.toLocaleString("es-CO") + " ofertas";
    vacio.hidden = n > 0;
  }
  [buscar, orden, obs].forEach(x => x.addEventListener("input", aplicar));
  aplicar();
})();
</script>
"""


def portada(ofertas, inflados, stats, cfg):
    reales = [o for o in ofertas if o["veredicto"] == "real"]
    pocas_reales = len(reales) < 12
    destacada = (reales or ofertas or [None])[0]
    tiendas = sorted({(o["tienda"], o["tienda_nombre"]) for o in ofertas}, key=lambda x: x[1])
    lema = cfg.get("lema") or "Rebajas comprobadas con el historial de precios."
    n_prod = f"{stats['productos']:,}".replace(",", ".")
    intro = (f'<section class="intro"><h1>{e(lema)}</h1>'
             f'<p>Revisamos {n_prod} '
             f'productos de {stats["tiendas"]} tiendas colombianas dos veces al día. '
             'Una rebaja sale aquí cuando el precio de hoy es menor que el que el producto tuvo de verdad, '
             'no frente al "antes" que pone la tienda.</p>'
             + f'<p class="cifras">Actualizado el {fecha_larga(stats["generado"], True).rstrip(".")}. '
             f'Llevamos {dias_texto(stats["dias_historial"])} midiendo precios.</p></section>')
    prueba = ""
    if destacada:
        o = destacada
        img = url_segura(o["imagen"])
        titulo = "La rebaja de verdad más grande de hoy" if o["veredicto"] == "real" else "La bajada más grande que estamos observando"
        prueba = (f'<section class="prueba" aria-label="{e(titulo)}"><div class="prueba-izq">'
                  f'<p class="prueba-titulo">{e(titulo)}</p>'
                  + (f'<img class="prueba-img" src="{e(img)}" alt="" referrerpolicy="no-referrer" '
                     'onerror="this.remove()">' if img else "")
                  + f'<h2>{e(o["nombre"])}</h2><p class="oferta-tienda">{e(o["tienda_nombre"])}</p>'
                  f'<div><span class="sticker sticker-grande">{pesos(o["precio"])}</span></div>'
                  f'<p class="antes">Lo vimos en <s>{pesos(o["referencia"])}</s></p>'
                  f'<p class="veredicto v-{o["veredicto"]}">{e(texto_veredicto(o))}</p>'
                  f'<div><a class="boton" href="oferta/{e(o["slug"])}.html">Ver la prueba completa</a></div>'
                  f'</div><div class="prueba-der"><div class="grafico" style="border:0;padding:0;background:transparent">'
                  f'{svg_grafico(o)}</div></div></section>')
    aviso_obs = ""
    if pocas_reales:
        aviso_obs = ('<p class="nota">Una rebaja recibe el sello de rebaja de verdad cuando tenemos al menos '
                     f'{int(cfg.get("dias_minimos", 7))} días de historial del producto. Mientras se completa, '
                     'también mostramos las bajadas que estamos observando.</p>')
    chips = ['<button class="chip" type="button" aria-pressed="true" data-tienda="">Todas</button>']
    chips += [f'<button class="chip" type="button" aria-pressed="false" data-tienda="{e(t)}">{e(n)}</button>'
              for t, n in tiendas]
    filtros = (f'<section class="filtros" aria-label="Filtrar ofertas"><div class="envoltura" style="padding:0">'
               '<div class="filtros-fila">'
               '<input type="search" id="buscar" placeholder="Busca un producto o marca" aria-label="Buscar">'
               '<select id="orden" aria-label="Ordenar"><option value="pct">Mayor descuento de verdad</option>'
               '<option value="ahorro">Mayor ahorro en pesos</option><option value="fecha">Más recientes</option></select>'
               f'<label class="casilla"><input type="checkbox" id="obs" {"checked" if pocas_reales else ""}> '
               'Incluir bajadas en observación</label></div>'
               f'<div class="filtros-fila" style="margin-top:8px">{"".join(chips)}</div>'
               '<p class="conteo" id="conteo" aria-live="polite"></p></div></section>')
    rejilla = ('<div class="rejilla">' + "".join(tarjeta(o, "") for o in ofertas) + "</div>"
               '<p class="vacio" id="vacio" hidden>No hay ofertas con ese filtro. Prueba con otra tienda o '
               'incluye las bajadas en observación.</p>')
    sec_inflados = ""
    if inflados:
        items = "".join(
            f'<a class="inflado" href="oferta/{e(o["slug"])}.html"><strong>{e(o["nombre"])} ({e(o["tienda_nombre"])})</strong>'
            f'<span>{e(texto_veredicto(o))}</span></a>' for o in inflados[:12])
        sec_inflados = (f'<section class="seccion"><h2>Esto es cuento</h2>'
                        '<p>El precio subió en las semanas previas y la "rebaja" solo lo devuelve a donde estaba. '
                        'Cada caso enlaza a su historial.</p>'
                        f'<div class="inflados">{items}</div></section>')
    cuerpo = (f'<div class="envoltura">{intro}{prueba}{aviso_obs}</div>{filtros}'
              f'<div class="envoltura">{rejilla}{sec_inflados}</div>{SCRIPT_PORTADA}')
    return cuerpo


def pagina_oferta(o, cfg):
    img = url_segura(o["imagen"])
    tienda_url = enlace_tienda(o, cfg)
    url_propia = cfg["_base_url"] + f"oferta/{o['slug']}.html"
    texto_wa = f"{o['nombre']} a {pesos(o['precio'])} en {o['tienda_nombre']}. {texto_veredicto(o)} {url_propia}"
    filas = "".join(f"<tr><td>{e(fecha_larga(f, True))}</td><td>{pesos(p)}</td></tr>"
                    for f, p in reversed(o["historial"][-12:]))
    cuerpo = f"""<div class="envoltura">
<p class="migas"><a href="../index.html">Ofertas</a> / {e(o['tienda_nombre'])}</p>
<article class="ficha">
  <div class="ficha-img">{f'<img src="{e(img)}" alt="{e(o["nombre"])}" referrerpolicy="no-referrer">' if img else ''}</div>
  <div>
    <h1>{e(o['nombre'])}</h1>
    <p class="tienda">{e(o['tienda_nombre'])}{(', ' + e(o['marca'])) if o['marca'] else ''}</p>
    <div class="precios"><span class="sticker sticker-grande">{pesos(o['precio'])}</span>
      <span class="antes">{('Precio "antes" inflado <s>' + pesos(o['inflado']['precio_inflado']) + '</s>') if o['veredicto'] == 'inflado' else ('Precio usual <s>' + pesos(o['referencia']) + '</s>')}</span></div>
    <p class="veredicto v-{o['veredicto']}">{e(texto_veredicto(o))}</p>
    <p>{explicacion(o)}</p>
    <div class="acciones">
      {f'<a class="boton" href="{e(tienda_url)}" rel="nofollow sponsored noopener" target="_blank">Ir a {e(o["tienda_nombre"])}</a>' if tienda_url else ''}
      <a class="boton boton-wa" href="https://wa.me/?text={quote(texto_wa)}" rel="noopener" target="_blank">Compartir por WhatsApp</a>
    </div>
    <div class="grafico">{svg_grafico(o, ancho=520, alto=230)}</div>
    <table class="tabla-hist"><tbody>{filas}</tbody></table>
    <p class="nota">Precios que vimos en {e(o['tienda_nombre'])} desde que empezamos a seguir este producto.
    El precio puede haber cambiado desde nuestra última revisión ({e(fecha_larga(cfg['_generado'], True))}).</p>
  </div>
</article>
</div>"""
    desc = f"{pesos(o['precio'])} en {o['tienda_nombre']}. {texto_veredicto(o)}"
    return pagina(cfg, f"{o['nombre']}: {pesos(o['precio'])}", desc, cuerpo, "../", f"oferta/{o['slug']}.html", img)


def pagina_metodo(cfg):
    n = int(cfg.get("dias_minimos", 7))
    u = int(cfg.get("umbral_real", 10))
    r = int(cfg.get("dias_referencia", 30))
    cuerpo = f"""<div class="envoltura"><article class="texto">
<h1>Cómo sabemos si es rebaja o cuento</h1>
<p>Muchas "ofertas" comparan contra un precio anterior que nadie pagó. Nosotros comparamos contra precios que
vimos con nuestros propios ojos, revisando las tiendas dos veces al día.</p>
<h2>Lo que hacemos</h2>
<ol>
<li>Revisamos los catálogos de las tiendas cada mañana y cada tarde, y guardamos el precio de cada producto.</li>
<li>Cuando un precio baja, calculamos su <b>precio usual</b>: el precio que el producto tuvo la mayor parte del tiempo
en los {r} días anteriores a la rebaja.</li>
<li>Si el precio de hoy es al menos {u} % menor que ese precio usual, y llevamos {n} días o más siguiendo el producto,
la marcamos como <b>rebaja de verdad</b>.</li>
<li>Si el producto subió de precio en esas semanas y la "rebaja" solo lo devuelve a donde estaba, la marcamos como
<b>cuento</b>.</li>
<li>Si llevamos menos de {n} días siguiéndolo, la mostramos como <b>en observación</b> hasta que el historial lo confirme.</li>
</ol>
<h2>Lo que no hacemos</h2>
<ul>
<li>No usamos el precio "antes" que publica la tienda para calcular el descuento. Lo mostramos solo como referencia.</li>
<li>No aceptamos pago de las tiendas por cambiar un veredicto.</li>
<li>No inventamos precios: cada oferta enlaza a su historial completo.</li>
</ul>
<h2>Límites</h2>
<p>Revisamos dos veces al día, así que una rebaja de pocas horas puede escaparse, y un precio puede cambiar después
de nuestra última revisión. Algunas tiendas tienen precios distintos por ciudad: registramos el que muestran por defecto
en su sitio web. Descuentos con tarjetas o cupones específicos no se incluyen en el precio.</p>
</article></div>"""
    return pagina(cfg, f"Cómo verificamos | {cfg.get('nombre', 'Descuento Real')}",
                  "Comparamos cada rebaja con el precio que el producto tuvo de verdad en el último mes.",
                  cuerpo, "", "como-verificamos.html")


def pagina_legal(cfg):
    nombre = e(cfg.get("nombre", "Descuento Real"))
    contacto = cfg.get("contacto")
    cuerpo = f"""<div class="envoltura"><article class="texto">
<h1>Aviso legal</h1>
<p>{nombre} es un sitio informativo que publica precios de productos tomados de los sitios web públicos de
tiendas en Colombia. No vendemos productos, no procesamos pagos y no tenemos relación comercial con las tiendas,
salvo los enlaces de afiliado que se indiquen.</p>
<h2>Precios y disponibilidad</h2>
<p>Los precios y la disponibilidad pueden cambiar en cualquier momento. El precio válido es siempre el que muestra la
tienda al momento de tu compra. Las condiciones de cada oferta (envío, garantía, unidades, medios de pago) son
responsabilidad de la tienda.</p>
<h2>Enlaces de afiliado</h2>
<p>Algunos enlaces pueden ser de afiliado: si compras a través de ellos, {nombre} puede recibir una comisión sin costo
adicional para ti. Las comisiones no influyen en el veredicto de ninguna oferta.</p>
<h2>Marcas e imágenes</h2>
<p>Los nombres de productos, marcas e imágenes pertenecen a sus respectivos dueños y se muestran solo para identificar
el producto.</p>
<h2>Datos personales</h2>
<p>Este sitio no pide registro ni guarda datos personales de sus visitantes.</p>
{f'<h2>Contacto</h2><p>Para correcciones o solicitudes escribe a <a href="mailto:{e(contacto)}">{e(contacto)}</a>.</p>' if contacto else ''}
</article></div>"""
    return pagina(cfg, f"Aviso legal | {cfg.get('nombre', 'Descuento Real')}",
                  "Condiciones de uso, enlaces de afiliado y datos personales.", cuerpo, "", "aviso-legal.html")


def pagina_ml(cfg):
    """Destino de la autorización de Mercado Libre: muestra el código para copiarlo."""
    cuerpo = """<div class="envoltura"><article class="texto">
<h1>Autorización de Mercado Libre</h1>
<p id="estado">Buscando el código…</p>
<p><code id="codigo" style="font-size:20px;background:#fff;padding:8px 12px;border-radius:8px;display:inline-block"></code></p>
<p><button class="boton" type="button" id="copiar" hidden>Copiar código</button></p>
<p class="nota">Pégalo en GitHub: Actions → Herramientas → Run workflow → acción <b>ml-autorizar</b>, campo
<b>codigo</b>. El código vence en pocos minutos y sirve una sola vez.</p>
</article></div>
<script>
const c = new URLSearchParams(location.search).get("code");
const est = document.getElementById("estado");
if (c) { document.getElementById("codigo").textContent = c; est.textContent = "Este es tu código:";
  const b = document.getElementById("copiar"); b.hidden = false;
  b.addEventListener("click", () => navigator.clipboard.writeText(c).then(() => b.textContent = "Copiado")); }
else { est.textContent = "No llegó ningún código. Vuelve a abrir el enlace de autorización."; }
</script>"""
    return pagina(cfg, "Autorización de Mercado Libre", "Página técnica del rastreador.", cuerpo, "", "ml.html",
                  extra_head='<meta name="robots" content="noindex">')


def generar(ofertas, stats, cfg, dir_sitio):
    """ofertas: lista ya ordenada (mejor primero), incluye inflados."""
    from .verificar import puntaje
    dir_sitio = Path(dir_sitio)
    cfg = dict(cfg)
    base = cfg.get("url") or ""
    if not base:
        repo = os.environ.get("GITHUB_REPOSITORY", "usuario/sitio")
        dueno, nombre_repo = repo.split("/", 1)
        base = f"https://{dueno.lower()}.github.io/{nombre_repo}/"
    cfg["_base_url"] = base if base.endswith("/") else base + "/"
    cfg["_generado"] = stats["generado"]

    validas = sorted([o for o in ofertas if o["veredicto"] in ("real", "observacion")], key=puntaje, reverse=True)
    inflados = sorted([o for o in ofertas if o["veredicto"] == "inflado"], key=lambda o: -o["inflado"]["precio_inflado"] / o["precio"])
    max_pag = int(cfg.get("max_paginas_oferta", 1500))
    max_portada = int(cfg.get("max_portada", 400))
    con_pagina = validas[:max_pag] + inflados[:100]

    for sub in ("oferta", "assets"):
        if (dir_sitio / sub).exists():
            shutil.rmtree(dir_sitio / sub)
        (dir_sitio / sub).mkdir(parents=True)
    shutil.copy(RAIZ_PROYECTO / "plantillas" / "estilo.css", dir_sitio / "assets" / "estilo.css")
    (dir_sitio / "index.html").write_text(
        pagina(cfg, f"{cfg.get('nombre', 'Descuento Real')}: rebajas de verdad en Colombia",
               cfg.get("lema") or "Rebajas comprobadas con el historial de precios.",
               portada(validas[:max_portada], inflados, stats, cfg), "", "",
               (validas[0]["imagen"] if validas else "")), "utf-8")
    for o in con_pagina:
        (dir_sitio / "oferta" / f"{o['slug']}.html").write_text(pagina_oferta(o, cfg), "utf-8")
    (dir_sitio / "como-verificamos.html").write_text(pagina_metodo(cfg), "utf-8")
    (dir_sitio / "ml.html").write_text(pagina_ml(cfg), "utf-8")
    (dir_sitio / "aviso-legal.html").write_text(pagina_legal(cfg), "utf-8")
    urls = ["", "como-verificamos.html", "aviso-legal.html"] + [f"oferta/{o['slug']}.html" for o in con_pagina]
    (dir_sitio / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"<url><loc>{e(cfg['_base_url'] + u)}</loc></url>\n" for u in urls) + "</urlset>\n", "utf-8")
    (dir_sitio / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nDisallow: /tablero/\nDisallow: /ml.html\nSitemap: {cfg['_base_url']}sitemap.xml\n", "utf-8")
    resumen = [{"slug": o["slug"], "tienda": o["tienda_nombre"], "nombre": o["nombre"], "precio": o["precio"],
                "referencia": o["referencia"], "real": round(o["real"], 4), "veredicto": o["veredicto"],
                "minimo": o["minimo"], "imagen": o["imagen"], "url_tienda": enlace_tienda(o, cfg)}
               for o in con_pagina]
    (dir_sitio / "datos").mkdir(exist_ok=True)
    (dir_sitio / "datos" / "ofertas.json").write_text(json.dumps(resumen, ensure_ascii=False), "utf-8")
    log.info("Sitio público: %d ofertas (%d comprobadas, %d en observación, %d infladas), %d páginas",
             len(validas), sum(o["veredicto"] == "real" for o in validas),
             sum(o["veredicto"] == "observacion" for o in validas), len(inflados), len(con_pagina))
    return {"validas": validas, "inflados": inflados, "base": cfg["_base_url"]}
