from .mercadolibre import MercadoLibre
from .sitemap import Sitemap
from .vtex import Vtex

ADAPTADORES = {"vtex": Vtex, "sitemap": Sitemap, "mercadolibre": MercadoLibre}
