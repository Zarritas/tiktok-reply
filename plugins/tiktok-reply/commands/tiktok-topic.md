---
description: Configura la temática del TikTok que se enlaza al final de cada respuesta
argument-hint: [ver | <tema> | @creador | hashtags <tema> <h1> <h2> | buscar <tema> | modo <hybrid|pool|feed> | on | off]
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/tiktok_cli.py:*), WebSearch, WebFetch
---

# Configurar tiktok-reply

El CLI de configuración es `${CLAUDE_PLUGIN_ROOT}/tiktok_cli.py`. Ejecútalo con Bash.
La config vive en `~/.claude/tiktok-reply.json`; el hook la relee en cada mensaje, así
que **los cambios aplican al instante, sin reiniciar la sesión**.

Petición del usuario: **$ARGUMENTS**

## Cómo interpretar la petición

Sin argumentos, o `ver` / `estado` / `show`
: Ejecuta `tiktok_cli.py show` y resume el estado en español: tema activo, modo,
  hashtags, cuántos vídeos hay en el pool y la muestra del mensaje.

Un nombre de tema (`gatos`, `humor negro`, `bateria`, …)
: Ejecuta `tiktok_cli.py set <tema>`. Si el tema es nuevo, el CLI lo crea derivando
  el hashtag de su nombre. Cuando el nombre dé un hashtag pobre o poco usado en
  TikTok, propón 3-4 hashtags mejores y aplícalos con `hashtags <tema> <h1> <h2> …`.

`hashtags <tema> <h1> <h2> …`
: Ejecuta `tiktok_cli.py hashtags <tema> <h1> <h2> …` tal cual.

Un creador (`@maroi700`, «los vídeos de tal cuenta»)
: Crea o reutiliza un tema para esa cuenta y ejecuta
  `tiktok_cli.py authors <tema> @handle`, que verifica contra TikTok que la cuenta
  existe y cachea su nombre público. Si el handle no se valida, **no lo fuerces**:
  es un typo o la cuenta no existe — dilo y pide el handle correcto.
  Después ofrece llenar el pool con vídeos suyos (`buscar`), que es lo que
  convierte el enlace en un vídeo concreto en lugar del perfil.

Si el nombre que da el usuario no es una temática reconocible y podría ser una
cuenta o un typo, pregunta antes de configurarlo: en modo `feed` un hashtag
inexistente lleva a una parrilla vacía.

`buscar <tema>` / «rellena el pool» / «quiero vídeos concretos»
: Puebla el pool de vídeos concretos de ese tema — ver el procedimiento abajo.

`modo <hybrid|pool|feed>`, `prefijo <emoji>`, `on`, `off`, `lista`, `preview`
: Mapean a `mode`, `prefix`, `on`, `off`, `list`, `preview`.

`limpiar` / «quita los caídos»
: Ejecuta `tiktok_cli.py prune [tema]`.

Si la petición es ambigua, ejecuta `show` primero y pregunta con lo que veas.

## Poblar el pool de vídeos concretos

TikTok no tiene búsqueda programática (el SSR va con captcha y los buscadores
bloquean el scraping), así que las URLs se descubren aquí, con tus herramientas:

1. Busca con **WebSearch** consultas como `site:tiktok.com <tema>`, `tiktok <tema> viral`
   o `"tiktok.com/@" <tema>`. Lanza 2-3 búsquedas con ángulos distintos.
2. Recoge las URLs con la forma `https://www.tiktok.com/@usuario/video/<id>`.
   Descarta feeds (`/tag/`, `/search`), perfiles sin `/video/` y agregadores.
3. Pásalas todas de golpe: `tiktok_cli.py add <tema> <url1> <url2> …`
   El CLI valida cada una contra el oembed oficial de TikTok y guarda el título y
   el autor reales; lo que esté borrado o sea privado se descarta solo.
4. Informa de cuántas entraron y cuántas se descartaron. Si entraron 0, dilo
   claramente y recuerda que en modo `hybrid` el hook sigue enlazando el hashtag.

**No inventes URLs de TikTok jamás**: un ID inventado da un enlace roto. Solo añade
URLs que hayas visto en resultados de búsqueda reales — y si el `add` las descarta,
son inválidas, no lo fuerces.

## Al terminar

Cierra siempre con el estado efectivo en una o dos líneas: tema activo, modo y qué
va a ver el usuario al final del siguiente mensaje.
