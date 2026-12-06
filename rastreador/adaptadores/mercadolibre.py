"""Mercado Libre Colombia (experimental).

Mercado Libre tiene millones de publicaciones de vendedores, así que no se barre completo:
se rastrean las búsquedas y categorías que definas en config.yaml.
Su API exige credenciales de una aplicación de desarrollador (gratis):
  secretos ML_CLIENT_ID y ML_CLIENT_SECRET en GitHub (ver README).
"""

import logging
import os
import time
from urllib.parse import quote

from .. import Producto

log = logging.getLogger(__name__)
API = "https://api.mercadolibre.com"


class MercadoLibre:
    def __init__(self, cfg, cliente, almacen, limite, hilos=4):
        self.cfg = cfg
        self.id = cfg["id"]
        self.cliente = cliente
        self.almacen = almacen
        self.limite = limite
        self.completo = True
        self.sitio = cfg.get("sitio", "MCO")

    def _token(self):
        cid, sec = os.environ.get("ML_CLIENT_ID"), os.environ.get("ML_CLIENT_SECRET")
        if not cid or not sec:
            return None
        r = self.cliente.s.post(f"{API}/oauth/token", data={
            "grant_type": "client_credentials", "client_id": cid, "client_secret": sec}, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"Mercado Libre rechazó las credenciales: {r.status_code} {r.text[:200]}")
        return r.json().get("access_token")

    def recorrer(self):
        token = self._token()
        cab = {"Authorization": f"Bearer {token}"} if token else {}
        if not token:
            log.warning("mercadolibre: sin ML_CLIENT_ID/ML_CLIENT_SECRET; se intenta sin credenciales")
        consultas = [("q", b) for b in self.cfg.get("busquedas") or []]
        consultas += [("category", c) for c in self.cfg.get("categorias") or []]
        tope = min(int(self.cfg.get("resultados_por_busqueda", 500)), 1000)
        for campo, valor in consultas:
            for offset in range(0, tope, 50):
                if time.monotonic() > self.limite:
                    self.completo = False
                    return
                url = (f"{API}/sites/{self.sitio}/search?{campo}={quote(str(valor))}"
                       f"&offset={offset}&limit=50")
                datos, resp = self.cliente.json(url, headers=cab)
                if not isinstance(datos, dict):
                    cod = resp.status_code if resp is not None else "sin conexión"
                    raise RuntimeError(f"Mercado Libre respondió {cod} para '{valor}'. "
                                       "Revisa las credenciales (README).")
                resultados = datos.get("results") or []
                for it in resultados:
                    precio = it.get("price")
                    if not precio:
                        continue
                    yield Producto(
                        id=f"{self.id}:{it.get('id')}",
                        nombre=it.get("title") or "",
                        precio=float(precio),
                        precio_lista=float(it["original_price"]) if it.get("original_price") else None,
                        url=it.get("permalink") or "",
                        disponible=(it.get("available_quantity") or 1) > 0,
                        vendedor=str((it.get("seller") or {}).get("nickname") or (it.get("seller") or {}).get("id") or ""),
                        categoria=it.get("category_id") or "",
                        imagen=it.get("thumbnail") or "",
                    )
                total = (datos.get("paging") or {}).get("total") or 0
                if offset + 50 >= total or len(resultados) < 50:
                    break
