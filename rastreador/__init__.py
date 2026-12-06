"""Rastreador de precios para tiendas en Colombia."""

from dataclasses import dataclass, field
from typing import Optional

__version__ = "1.0.0"


@dataclass
class Producto:
    """Un producto (SKU) tal como se ve en una tienda en un momento dado."""

    id: str                      # "<tienda>:<sku>"
    nombre: str
    precio: float                # precio que se paga hoy
    url: str = ""
    precio_lista: Optional[float] = None   # precio "antes" / tachado
    disponible: bool = True
    marca: str = ""
    vendedor: str = ""
    categoria: str = ""
    imagen: str = ""
    extra: dict = field(default_factory=dict)
