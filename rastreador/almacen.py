"""Base de datos SQLite por tienda: precio actual de cada producto + historial de cambios."""

import sqlite3
from datetime import datetime, timezone

ESQUEMA = """
CREATE TABLE IF NOT EXISTS productos(
    id TEXT PRIMARY KEY,
    nombre TEXT, marca TEXT, vendedor TEXT, categoria TEXT, url TEXT, imagen TEXT,
    precio REAL, precio_lista REAL, disponible INTEGER,
    precio_min REAL, precio_max REAL,
    primera_vez TEXT, ultima_vez TEXT, ultimo_cambio TEXT
);
-- tipo: nuevo | baja | sube | agotado | disponible
CREATE TABLE IF NOT EXISTS cambios(
    id TEXT, fecha TEXT, tipo TEXT,
    precio_anterior REAL, precio_nuevo REAL, precio_lista REAL,
    minimo_historico INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_cambios_fecha ON cambios(fecha);
CREATE INDEX IF NOT EXISTS ix_cambios_id ON cambios(id);
CREATE TABLE IF NOT EXISTS ejecuciones(
    fecha TEXT, vistos INTEGER, nuevos INTEGER, bajas INTEGER, subidas INTEGER,
    errores INTEGER, segundos REAL, completo INTEGER, nota TEXT
);
CREATE TABLE IF NOT EXISTS urls(
    url TEXT PRIMARY KEY, revisada TEXT, fallos INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_urls_revisada ON urls(revisada);
CREATE TABLE IF NOT EXISTS estado(clave TEXT PRIMARY KEY, valor TEXT);
"""


def ahora_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Almacen:
    def __init__(self, ruta):
        self.ruta = str(ruta)
        self.con = sqlite3.connect(self.ruta)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(ESQUEMA)
        self.pendientes = 0
        self.fecha = ahora_iso()
        self.contadores = {"vistos": 0, "nuevos": 0, "bajas": 0, "subidas": 0, "errores": 0}
        self._vistos_ejecucion = set()

    # ---------------- estado clave/valor ----------------
    def leer_estado(self, clave, defecto=None):
        fila = self.con.execute("SELECT valor FROM estado WHERE clave=?", (clave,)).fetchone()
        return fila[0] if fila else defecto

    def guardar_estado(self, clave, valor):
        self.con.execute(
            "INSERT INTO estado(clave, valor) VALUES(?, ?) "
            "ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
            (clave, str(valor)),
        )

    # ---------------- productos ----------------
    def registrar(self, p):
        """Guarda la observación de un producto y anota el cambio si lo hubo.
        Devuelve el tipo de cambio ('nuevo', 'baja', 'sube', None…)."""
        if p.precio is None or p.precio <= 0 or not p.id:
            self.contadores["errores"] += 1
            return None
        if p.id in self._vistos_ejecucion:
            return None
        self._vistos_ejecucion.add(p.id)
        self.contadores["vistos"] += 1

        precio = round(float(p.precio), 2)
        lista = round(float(p.precio_lista), 2) if p.precio_lista else None
        if lista is not None and lista <= precio:
            lista = None
        f = self.fecha
        ant = self.con.execute(
            "SELECT precio, disponible, precio_min, precio_max FROM productos WHERE id=?", (p.id,)
        ).fetchone()

        tipo = None
        if ant is None:
            tipo = "nuevo"
            self.con.execute(
                "INSERT INTO productos(id,nombre,marca,vendedor,categoria,url,imagen,precio,precio_lista,"
                "disponible,precio_min,precio_max,primera_vez,ultima_vez,ultimo_cambio) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (p.id, p.nombre, p.marca, p.vendedor, p.categoria, p.url, p.imagen, precio, lista,
                 int(p.disponible), precio, precio, f, f, f),
            )
            self.con.execute(
                "INSERT INTO cambios(id,fecha,tipo,precio_anterior,precio_nuevo,precio_lista) "
                "VALUES(?,?,?,?,?,?)", (p.id, f, "nuevo", None, precio, lista))
            self.contadores["nuevos"] += 1
        else:
            anterior = ant["precio"]
            pmin = ant["precio_min"] if ant["precio_min"] is not None else anterior
            pmax = ant["precio_max"] if ant["precio_max"] is not None else anterior
            ultimo_cambio_sql = "ultimo_cambio"
            if anterior is None or abs(precio - anterior) >= 1:
                tipo = "baja" if anterior is not None and precio < anterior else "sube"
                minimo = int(precio < pmin)
                self.con.execute(
                    "INSERT INTO cambios(id,fecha,tipo,precio_anterior,precio_nuevo,precio_lista,minimo_historico) "
                    "VALUES(?,?,?,?,?,?,?)", (p.id, f, tipo, anterior, precio, lista, minimo))
                self.contadores["bajas" if tipo == "baja" else "subidas"] += 1
                ultimo_cambio_sql = "?"
            elif bool(ant["disponible"]) != bool(p.disponible):
                t = "disponible" if p.disponible else "agotado"
                self.con.execute(
                    "INSERT INTO cambios(id,fecha,tipo,precio_anterior,precio_nuevo,precio_lista) "
                    "VALUES(?,?,?,?,?,?)", (p.id, f, t, anterior, precio, lista))
            params = [p.nombre, p.marca, p.vendedor, p.categoria, p.url, p.imagen, precio, lista,
                      int(p.disponible), min(pmin, precio), max(pmax, precio), f]
            if ultimo_cambio_sql == "?":
                params.append(f)
            params.append(p.id)
            self.con.execute(
                "UPDATE productos SET nombre=?, marca=?, vendedor=?, categoria=?, url=?, imagen=?, "
                "precio=?, precio_lista=?, disponible=?, precio_min=?, precio_max=?, ultima_vez=?, "
                f"ultimo_cambio={ultimo_cambio_sql} WHERE id=?", params)

        self.pendientes += 1
        if self.pendientes >= 500:
            self.con.commit()
            self.pendientes = 0
        return tipo

    # ---------------- URLs (tiendas por sitemap) ----------------
    def agregar_urls(self, urls):
        self.con.executemany("INSERT OR IGNORE INTO urls(url) VALUES(?)", ((u,) for u in urls))
        self.con.commit()

    def urls_pendientes(self, n):
        filas = self.con.execute(
            "SELECT url FROM urls WHERE fallos < 3 "
            "ORDER BY (revisada IS NOT NULL), revisada LIMIT ?", (int(n),)).fetchall()
        return [f[0] for f in filas]

    def marcar_url(self, url, ok):
        if ok:
            self.con.execute(
                "INSERT INTO urls(url, revisada, fallos) VALUES(?, ?, 0) "
                "ON CONFLICT(url) DO UPDATE SET revisada=excluded.revisada, fallos=0",
                (url, self.fecha))
        else:
            self.con.execute(
                "INSERT INTO urls(url, revisada, fallos) VALUES(?, ?, 1) "
                "ON CONFLICT(url) DO UPDATE SET revisada=excluded.revisada, fallos=fallos+1",
                (url, self.fecha))

    def total_urls(self):
        return self.con.execute("SELECT COUNT(*) FROM urls").fetchone()[0]

    # ---------------- cierre ----------------
    def cerrar(self, segundos, completo, nota=""):
        c = self.contadores
        self.con.execute(
            "INSERT INTO ejecuciones(fecha,vistos,nuevos,bajas,subidas,errores,segundos,completo,nota) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (self.fecha, c["vistos"], c["nuevos"], c["bajas"], c["subidas"], c["errores"],
             round(segundos, 1), int(completo), nota[:500]))
        self.con.commit()
        self.con.execute("VACUUM")
        self.con.close()
