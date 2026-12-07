# Rastreador de precios Colombia

Revisa automáticamente los precios de tiendas colombianas dos veces al día, guarda el historial de cada cambio y te envía un correo cuando un precio baja. Incluye un tablero web para buscar productos, comparar entre tiendas y ver la gráfica de precios de cada uno.

Corre gratis en **GitHub Actions**. No necesitas un servidor ni dejar tu computador encendido.

| Tienda | Cómo se rastrea | Cobertura |
|---|---|---|
| Carulla, Olímpica, D1, Jumbo | API pública de catálogo (VTEX) | Catálogo completo en cada ejecución |
| Alkosto, Ktronix, Falabella, Homecenter | Mapa del sitio + página de cada producto | Por tandas: el catálogo completo se recorre en varios días. Tus productos vigilados se revisan en cada ejecución |
| Mercado Libre | API oficial, por búsquedas y categorías | Lo que definas (tiene millones de publicaciones de terceros y no se puede recorrer entero) |
| Ara | — | No tiene catálogo con precios en la web (solo app y folletos), así que no se puede rastrear |
| Éxito | — | Bloquea con Cloudflare las consultas automáticas desde servidores (HTTP 403). Desactivada |
| Metro | — | Su dominio no responde. Desactivada (usa Jumbo, del mismo grupo) |

Para agregar otra tienda que use VTEX (Pepe Ganga, Panamericana, Locatel, etc.), basta con añadirla en `config.yaml` con `tipo: vtex`.

---

## Instalación (unos 15 minutos, una sola vez)

### 1. Crea el repositorio
1. Crea una cuenta en [github.com](https://github.com) si no tienes.
2. Arriba a la derecha, haz clic en **+ → New repository**. Nombre: `rastreador-precios`. Visibilidad: **Public** (ver la nota al final). Luego, **Create repository**.
3. En la página del repositorio vacío, haz clic en **uploading an existing file** y arrastra **todo el contenido** de la carpeta descomprimida, incluida la carpeta `.github`. Luego, **Commit changes**.
   - En Mac, la carpeta `.github` está oculta. En Finder, presiona `Cmd + Shift + .` para verla.
   - Revisa que en el repositorio quedó el archivo `.github/workflows/rastrear.yml`. Si no quedó, créalo con **Add file → Create new file**: escribe `.github/workflows/rastrear.yml` como nombre y pega el contenido.

### 2. Da permisos al rastreador
1. **Settings → Actions → General → Workflow permissions**: elige **Read and write permissions** y guarda.
2. **Settings → Pages → Build and deployment → Source**: elige **GitHub Actions**.

### 3. Configura el correo (Gmail)
1. Tu cuenta de Google debe tener activada la verificación en dos pasos.
2. Entra a [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) y crea una contraseña de aplicación con el nombre "Rastreador". Copia las 16 letras.
3. En el repositorio, ve a **Settings → Secrets and variables → Actions → New repository secret** y crea estos secretos:

| Nombre | Valor |
|---|---|
| `SMTP_USUARIO` | tu correo de Gmail |
| `SMTP_CLAVE` | la contraseña de aplicación de 16 letras |
| `CORREO_DESTINO` | (opcional) correo o correos que reciben las alertas, separados por coma. Si no lo creas, se usa `SMTP_USUARIO` |

Si usas Outlook u otro proveedor, crea también `SMTP_SERVIDOR` (por ejemplo, `smtp.office365.com`) y `SMTP_PUERTO` (`587`).

Para probar el correo: **Actions → Herramientas → Run workflow → correo-prueba**.

### 4. Primera ejecución
**Actions → Rastrear precios → Run workflow**. La primera ejecución tarda entre 30 y 90 minutos y crea la línea base. Las bajadas aparecen desde la segunda ejecución.

El sitio público queda en `https://TU-USUARIO.github.io/rastreador-precios/` y tu tablero personal en `https://TU-USUARIO.github.io/rastreador-precios/tablero/`. El enlace también aparece en cada correo.

---

## Uso diario

Todo se ajusta editando `config.yaml` en GitHub (abre el archivo y haz clic en el ícono del lápiz):

- **`vigilados`**: los productos que más te importan. Recibes aviso con **cualquier** bajada y cuando lleguen a tu `precio_objetivo`. Puedes identificarlos por palabras del nombre (sin importar tildes ni mayúsculas) o por la URL exacta.
- **`alertas`**: el % y los pesos mínimos para que una bajada general entre al correo. Las bajadas de más del 85 % se excluyen del resumen porque suelen ser errores. En tus vigilados sí se avisan, con una advertencia.
- **`tiendas`**: para pausar una tienda, pon `activa: false`. `paginas_por_ejecucion` controla qué tan rápido se recorre el catálogo de las tiendas por mapa del sitio.

**Frecuencia**: está programado a las 6:17 a.m. y 6:17 p.m. (hora Colombia). Para cambiarla, edita la línea `cron` en `.github/workflows/rastrear.yml`. Las horas van en UTC (hora Colombia + 5). Ejemplo para cada 6 horas: `"17 */6 * * *"`.

**El correo** trae solo las novedades desde el aviso anterior: primero tus vigilados y luego las mayores bajadas. Adjunta un CSV con la lista completa, que se abre bien en Excel. Si no hubo bajadas que superen los umbrales, no se envía nada.

**El tablero** tiene dos pestañas:
- **Bajadas** muestra las de los últimos 14 días, con filtros por tienda, % mínimo y "solo mínimos históricos".
- **Buscar producto** busca en una tienda o en todas a la vez y ordena del más barato al más caro. Toca un producto para ver su gráfica e historial.

**Historial completo**: cada tienda tiene su base SQLite en **Releases → Bases de datos** (archivos `.db.gz`). Puedes descargarla y abrirla con [DB Browser for SQLite](https://sqlitebrowser.org). La tabla `cambios` registra cada subida y bajada con fecha y hora.

---

## Sitio público: Descuento Real
Además de tu tablero personal (ahora en `/tablero/`), el repositorio publica un sitio para todo el mundo en la raíz de GitHub Pages. Muestra solo rebajas comprobadas contra el historial de precios:

- **Comprobada ✅**: el precio de hoy es al menos 10 % menor que el precio usual de los 30 días previos, y el producto lleva 7 días o más en seguimiento.
- **En observación**: bajó, pero aún no hay 7 días de historial.
- **Inflada ❌**: el precio subió en esas semanas y la "rebaja" solo lo devuelve a donde estaba.
- Cada oferta tiene su página con la gráfica del precio, un botón para compartir por WhatsApp y otro para ir a la tienda.
- También genera `sitemap.xml` para Google.
- Por defecto deja fuera a los vendedores externos del marketplace (`solo_vendedor_tienda`).

Todo se ajusta en la sección `sitio` de `config.yaml`: nombre, lema, dominio, redes sociales, umbrales y enlaces de afiliado.

**Canal de Telegram automático (opcional)**
1. En Telegram, habla con @BotFather, crea un bot y copia el token.
2. Crea tu canal y agrega el bot como administrador.
3. En GitHub crea los secretos `TELEGRAM_BOT_TOKEN` (el token) y `TELEGRAM_CANAL` (por ejemplo `@descuentoreal`).

Desde ahí, en cada revisión de precios se publican hasta 8 rebajas comprobadas nuevas, sin repetir.

**Dominio propio**: compra el dominio y configúralo en **Settings → Pages → Custom domain**. Después pon la dirección en `sitio.url`.

---

## Comunidades de ofertas (PROMOCAJITA, Ofertu)
Cada 30 minutos el rastreador lee los canales públicos de Telegram de estas comunidades (t.me/cajitatech y t.me/ofertu). Ahí publican descuentos de Amazon, cupones bancarios y ofertas locales.

- **Correo inmediato** cuando una publicación nueva coincide con tus `vigilados` o con las `palabras` de la sección `comunidades` de `config.yaml`.
- **Todas las publicaciones nuevas** llegan en el correo resumen de las 6 a.m. y 6 p.m., con el listado completo en un CSV adjunto.
- **Pestaña "Comunidades"** en el tablero, con lo publicado en los últimos 7 días. Esta pestaña se actualiza en cada revisión de precios.
- Para agregar otra comunidad que tenga canal público de Telegram, añádela en `comunidades → canales` con el nombre del canal (lo que va después de `t.me/`).

Los precios de Amazon suelen venir en dólares. Confirma el precio y las condiciones en la tienda antes de comprar.

---

## Mercado Libre (opcional)
La API de Mercado Libre exige una aplicación de desarrollador que tú autorizas una vez. Por defecto se rastrean solo **tiendas oficiales**, con las búsquedas de `config.yaml`.

1. Entra a [developers.mercadolibre.com.co](https://developers.mercadolibre.com.co) → **Mis aplicaciones → Crear aplicación**.
   - URI de redirección: `https://TU-USUARIO.github.io/rastreador-precios/ml.html`
   - Permisos: lectura y acceso sin conexión (offline access).
2. Copia el **App ID** y la **Secret Key** en los secretos `ML_CLIENT_ID` y `ML_CLIENT_SECRET`.
3. Abre en el navegador (cambia `APP_ID`):
   `https://auth.mercadolibre.com.co/authorization?response_type=code&client_id=APP_ID&redirect_uri=https://TU-USUARIO.github.io/rastreador-precios/ml.html`
4. Acepta. La página `ml.html` te muestra un código `TG-…`: cópialo.
5. En pocos minutos, antes de que venza: **Actions → Herramientas → Run workflow**, acción `ml-autorizar`, y pega el código.
6. En `config.yaml`, pon `activa: true` en la tienda `mercadolibre`.

El token se renueva solo en cada revisión. Se guarda cifrado con tu Secret Key en el release "bd".

---

## Si algo falla
- **Color del punto junto a cada tienda en el tablero**: verde significa que la tienda se recorrió completa. Ámbar significa que se recorrió en parte (se acabó el tiempo o fallaron algunas páginas). Rojo significa error; pasa el dedo o el mouse por encima para ver el detalle.
- **Detalle técnico**: en **Actions**, abre la última ejecución y luego el paso de la tienda.
- **Una tienda en rojo**: puede que la tienda bloquee las conexiones desde los servidores de GitHub o que haya cambiado su página. Para probar un producto puntual, usa **Actions → Herramientas → probar-url** y pega el enlace. Verás qué precio se logra leer.
- **GitHub pausa las tareas programadas** de repositorios sin actividad durante 60 días. Si te llega un correo de GitHub avisando eso, entra a **Actions** y vuelve a activarla.

## Notas
- **Repositorio público**: es gratis y sin límite de minutos de Actions. El tablero (GitHub Pages) también requiere repositorio público en el plan gratuito. Los datos son precios públicos de las tiendas. Tus contraseñas, guardadas como *secrets*, nunca quedan visibles.
  - Con un repositorio privado tendrías 2.000 minutos al mes, así que tendrías que bajar la frecuencia o desactivar tiendas, y el tablero no se publicaría.
- **Ritmo de consultas**: el rastreador espera un tiempo entre peticiones (`intervalo_segundos`) para no saturar las tiendas. No lo bajes demasiado.
- **Precios por ciudad**: algunas tiendas manejan precios distintos por ciudad. Se registra el precio que la tienda muestra por defecto en su sitio.
