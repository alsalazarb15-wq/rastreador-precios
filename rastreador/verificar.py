"""¿El descuento es real? Compara el precio de hoy con lo que el producto costó de verdad antes.

Para cada producto que bajó de precio recientemente:
  - precio de referencia = mediana del precio (ponderada por tiempo) en los 30 días ANTES de la bajada,
    usando solo precios que el rastreador vio. El "antes" que muestra la tienda no se usa.
  - "inflado": el precio subió dentro de esos 30 días y la "rebaja" solo lo devuelve a donde estaba.
  - "observacion": el producto lleva menos de `dias_minimos` en seguimiento: aún no hay historial suficiente.
  - "real": la rebaja frente a la referencia supera `umbral_real` %.
"""

from datetime import datetime, timedelta, timezone

FMT = "%Y-%m-%dT%H:%M:%SZ"


def _t(iso):
    return datetime.strptime(iso, FMT).replace(tzinfo=timezone.utc)


def _iso(dt):
    return dt.strftime(FMT)


def mediana_ponderada(segmentos):
    """segmentos: [(duracion_segundos, precio)] -> mediana del precio ponderada por duración."""
    segs = sorted((p, d) for d, p in segmentos if d > 0)
    total = sum(d for _, d in segs)
    if total <= 0:
        return None
    acum = 0
    for p, d in segs:
        acum += d
        if acum >= total / 2:
            return p
    return segs[-1][0]


def analizar_producto(prod, cambios, ahora, cfg):
    """prod: fila de productos; cambios: [(fecha, tipo, precio_nuevo)] en orden. Devuelve dict o None."""
    dias_ref = int(cfg.get("dias_referencia", 30))
    dias_min = float(cfg.get("dias_minimos", 7))
    umbral = float(cfg.get("umbral_real", 10)) / 100
    tope = float(cfg.get("ignorar_mayores_a", 85)) / 100

    pasos = [(_t(f), p) for f, tipo, p in cambios if tipo in ("nuevo", "baja", "sube") and p]
    if len(pasos) < 2:
        return None
    precio = prod["precio"]
    t_bajada, p_ultimo = pasos[-1]
    if abs(p_ultimo - precio) >= 1 or pasos[-2][1] <= precio:
        return None                      # el precio actual no viene de una bajada
    inicio_ventana = t_bajada - timedelta(days=dias_ref)
    segmentos = []
    for i, (t, p) in enumerate(pasos[:-1]):
        fin = pasos[i + 1][0]
        ini = max(t, inicio_ventana)
        if fin > ini:
            segmentos.append(((fin - ini).total_seconds(), p))
    ref = mediana_ponderada(segmentos)
    if not ref:
        return None
    real = max(0.0, (ref - precio) / ref)
    if real > tope:
        return None
    observado = (t_bajada - pasos[0][0]).total_seconds() / 86400
    previos = [p for _, p in pasos[:-1]]
    minimo = precio < min(previos)

    # ¿subió antes de "bajar"? (descuento inflado)
    inflado = None
    confiable = cfg.get("historial_confiable_desde")
    confiable = _t(confiable) if confiable else None
    for i in range(len(pasos) - 2, 0, -1):
        t, p = pasos[i]
        if t < inicio_ventana or (confiable and t < confiable):
            break
        p_antes = pasos[i - 1][1]
        if p > p_antes and precio >= p_antes * 0.97:
            inflado = {"fecha_subida": _iso(t), "precio_antes_de_subir": p_antes, "precio_inflado": p}
            break

    lista = prod["precio_lista"]
    anunciado = (lista - precio) / lista if lista and lista > precio else None
    if inflado:
        veredicto = "inflado"
        ref = max(ref, inflado["precio_antes_de_subir"])
    elif real < umbral:
        return None
    elif observado < dias_min:
        veredicto = "observacion"
    else:
        veredicto = "real"
    return {
        "precio": precio, "referencia": ref, "real": real, "ahorro": max(0.0, ref - precio),
        "anunciado": anunciado, "precio_lista": lista, "minimo": minimo,
        "observado_dias": observado, "fecha_bajada": _iso(t_bajada), "veredicto": veredicto,
        "inflado": inflado,
        "historial": [[_iso(t)[:16], p] for t, p in pasos if t >= ahora - timedelta(days=120)]
        or [[_iso(pasos[0][0])[:16], pasos[0][1]]],
    }


def _norm(t):
    import unicodedata
    t = unicodedata.normalize("NFKD", str(t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def es_vendedor_propio(vendedor, alias):
    v = _norm(vendedor)
    return not v or any(_norm(a) in v for a in alias)


def analizar_tienda(con, tienda, nombre_tienda, cfg, ahora=None, alias=None):
    ahora = ahora or datetime.now(timezone.utc)
    alias = alias or [nombre_tienda]
    vigencia = _iso(ahora - timedelta(days=float(cfg.get("dias_vigencia", 10))))
    visto = _iso(ahora - timedelta(days=2))
    precio_min = float(cfg.get("precio_minimo", 3000))
    excluir = [c.lower() for c in cfg.get("excluir_categorias") or []]
    filas = con.execute(
        "SELECT * FROM productos WHERE ultimo_cambio > ? AND ultima_vez > ? AND disponible = 1 "
        "AND precio >= ? AND precio_max > precio", (vigencia, visto, precio_min)).fetchall()
    filas = [f for f in filas if not any(e in (f["categoria"] or "").lower() for e in excluir)]
    if cfg.get("solo_vendedor_tienda", True):      # sin vendedores externos del marketplace
        filas = [f for f in filas if es_vendedor_propio(f["vendedor"], alias)]
    salida = []
    for i in range(0, len(filas), 500):
        bloque = filas[i:i + 500]
        ids = [f["id"] for f in bloque]
        hist = {}
        marcas = ",".join("?" * len(ids))
        for c in con.execute(f"SELECT id, fecha, tipo, precio_nuevo FROM cambios WHERE id IN ({marcas}) "
                             "ORDER BY fecha", ids):
            hist.setdefault(c[0], []).append((c[1], c[2], c[3]))
        for f in bloque:
            r = analizar_producto(f, hist.get(f["id"], []), ahora, cfg)
            if not r:
                continue
            loc = f["id"].split(":", 1)[1]
            r.update({
                "tienda": tienda, "tienda_nombre": nombre_tienda, "id": loc,
                "slug": f"{tienda}-{loc}".lower().replace("/", "-"),
                "nombre": f["nombre"] or "", "marca": f["marca"] or "", "categoria": f["categoria"] or "",
                "url": f["url"] or "", "imagen": f["imagen"] or "", "vendedor": f["vendedor"] or "",
            })
            salida.append(r)
    return salida


def puntaje(o):
    """Orden de la portada: descuento real, con bonus por mínimo histórico y por ahorro en pesos."""
    import math
    base = o["real"] * 100
    if o["minimo"]:
        base += 5
    base += min(10, math.log10(max(o["ahorro"], 1)) * 2)
    if o["veredicto"] == "observacion":
        base -= 15
    return base
