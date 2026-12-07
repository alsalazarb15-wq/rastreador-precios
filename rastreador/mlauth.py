"""Credenciales de Mercado Libre.

La API de Mercado Libre solo entrega tokens con autorización del usuario (grant_type
authorization_code) y luego los renueva con refresh_token. Cada renovación entrega un
refresh_token NUEVO, así que se guarda cifrado (con una clave derivada de ML_CLIENT_SECRET)
en el archivo _ml_token.enc del release "bd". El repositorio es público: sin el secreto,
ese archivo no sirve para nada.
"""

import base64
import hashlib
import json
import os
from pathlib import Path

import requests

API = "https://api.mercadolibre.com"


def _fernet():
    from cryptography.fernet import Fernet
    secreto = os.environ.get("ML_CLIENT_SECRET") or ""
    if not secreto:
        raise RuntimeError("Falta el secreto ML_CLIENT_SECRET")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secreto.encode()).digest()))


def guardar(ruta, datos):
    Path(ruta).write_bytes(_fernet().encrypt(json.dumps(datos).encode()))


def cargar(ruta):
    p = Path(ruta)
    if not p.exists():
        return None
    try:
        return json.loads(_fernet().decrypt(p.read_bytes()))
    except Exception:
        return None


def _pedir(datos):
    r = requests.post(f"{API}/oauth/token", data=datos,
                      headers={"accept": "application/json"}, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"Mercado Libre respondió {r.status_code}: {r.text[:300]}")
    return r.json()


def autorizar(codigo, redirect_uri, ruta):
    """Cambia el código de autorización (TG-…) por tokens y los guarda cifrados."""
    t = _pedir({"grant_type": "authorization_code", "client_id": os.environ["ML_CLIENT_ID"],
                "client_secret": os.environ["ML_CLIENT_SECRET"], "code": codigo.strip(),
                "redirect_uri": redirect_uri})
    guardar(ruta, {"refresh_token": t["refresh_token"]})
    return t


def token_de_acceso(ruta):
    """Renueva el token y guarda el refresh_token nuevo. Devuelve el access_token."""
    if not os.environ.get("ML_CLIENT_ID") or not os.environ.get("ML_CLIENT_SECRET"):
        return None
    datos = cargar(ruta) or {}
    refresh = datos.get("refresh_token") or os.environ.get("ML_REFRESH_TOKEN")
    if not refresh:
        raise RuntimeError("Mercado Libre aún no está autorizado: ejecuta Actions → Herramientas → "
                           "ml-autorizar (ver README)")
    t = _pedir({"grant_type": "refresh_token", "client_id": os.environ["ML_CLIENT_ID"],
                "client_secret": os.environ["ML_CLIENT_SECRET"], "refresh_token": refresh})
    guardar(ruta, {"refresh_token": t.get("refresh_token") or refresh})
    return t["access_token"]
