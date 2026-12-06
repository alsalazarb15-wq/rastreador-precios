"""Cliente HTTP con reintentos y espaciado por tienda (para no saturar los sitios)."""

import gzip
import json
import logging
import random
import threading
import time
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter

log = logging.getLogger(__name__)

AGENTE = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class Cliente:
    def __init__(self, intervalo=0.35, reintentos=3, timeout=40, hilos=4):
        self.intervalo = float(intervalo)
        self.reintentos = int(reintentos)
        self.timeout = timeout
        self.s = requests.Session()
        self.s.headers.update({
            "User-Agent": AGENTE,
            "Accept-Language": "es-CO,es;q=0.9,en;q=0.6",
            "Accept": "text/html,application/json,application/xml;q=0.9,*/*;q=0.8",
        })
        adaptador = HTTPAdapter(pool_connections=hilos * 2, pool_maxsize=hilos * 4)
        self.s.mount("https://", adaptador)
        self.s.mount("http://", adaptador)
        self._candado = threading.Lock()
        self._turno = {}
        self.peticiones = 0
        self.fallos = 0

    def _esperar_turno(self, host):
        with self._candado:
            ahora = time.monotonic()
            turno = max(ahora, self._turno.get(host, 0.0) + self.intervalo)
            self._turno[host] = turno
        if turno > ahora:
            time.sleep(turno - ahora)

    def get(self, url, **kw):
        """Devuelve la respuesta (aunque sea 404/403) o None si no hubo conexión."""
        host = urlparse(url).netloc
        r = None
        for intento in range(self.reintentos + 1):
            self._esperar_turno(host)
            try:
                self.peticiones += 1
                r = self.s.get(url, timeout=self.timeout, **kw)
            except requests.RequestException as e:
                log.debug("Error de red %s: %s", url, e)
                r = None
            if r is not None and (r.status_code < 400 or r.status_code in (400, 404, 410)):
                return r
            # 403/429/5xx o sin conexión: esperar y reintentar
            espera = (2 ** intento) * 2 + random.random() * 2
            if r is not None and r.status_code == 429:
                espera *= 3
            if intento < self.reintentos:
                time.sleep(espera)
        self.fallos += 1
        return r

    def texto(self, url, **kw):
        r = self.get(url, **kw)
        if r is None or r.status_code >= 400:
            return None
        contenido = r.content
        if contenido[:2] == b"\x1f\x8b":
            contenido = gzip.decompress(contenido)
            return contenido.decode("utf-8", errors="replace")
        r.encoding = r.encoding or "utf-8"
        return r.text

    def json(self, url, **kw):
        r = self.get(url, **kw)
        if r is None or r.status_code >= 400:
            return None, r
        try:
            return r.json(), r
        except (ValueError, json.JSONDecodeError):
            return None, r
