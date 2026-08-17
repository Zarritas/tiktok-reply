# tiktok-reply

Plugin de Claude Code que enlaza un TikTok de **la temática que tú configures** al
final de cada respuesta, como link clicable.

```
● Listo, los tests pasan.

🎬 [Cuando el junior toca producción un viernes — @devhumor](https://www.tiktok.com/@devhumor/video/7311…)
```

## Instalación

```
/plugin marketplace add ~/tiktok-reply
/plugin install tiktok-reply@tiktok-reply
```

Requiere Python 3 (solo stdlib, sin dependencias). Para desinstalar:
`/plugin uninstall tiktok-reply`.

## Configurar la temática

```
/tiktok-topic                        # estado actual + muestra del mensaje
/tiktok-topic gatos                  # cambia el tema activo (lo crea si no existe)
/tiktok-topic hashtags gatos gatos gatitos catsoftiktok
/tiktok-topic @maroi700               # sigue a un creador concreto
/tiktok-topic buscar programacion    # repone el pool con vídeos nuevos
/tiktok-topic modo feed              # hybrid | pool | feed
/tiktok-topic off                    # silenciar sin perder la config
```

Los cambios **aplican al instante**: el hook relee la config en cada mensaje, no hay
que reiniciar la sesión.

Para forzar un tema solo en una sesión, sin tocar la config:

```bash
TIKTOK_TOPIC=cocina claude
```

## Los tres modos

| Modo | Qué enlaza |
|------|-----------|
| `hybrid` (por defecto) | Un vídeo concreto del pool del tema; solo si ese pool está vacío, el feed del hashtag. Como los pools se llenan solos, en la práctica siempre enlaza un vídeo. |
| `pool` | Solo vídeos concretos, nunca un feed. Si el pool está vacío, el hook no dice nada. |
| `feed` | Solo feeds: perfiles de creador (`tiktok.com/@handle`) y hashtags (`tiktok.com/tag/<hashtag>`), en la misma rotación. Cero curación, contenido siempre fresco. |

## Seguir a un creador

Un tema puede apuntar a cuentas concretas, no solo a hashtags:

```
/tiktok-topic @maroi700
```

`authors <tema> @handle` verifica contra TikTok que la cuenta existe antes de
guardarla y cachea su nombre público, así que un typo se caza en el momento en vez
de acabar en un enlace roto. Perfiles y hashtags comparten la misma rotación en modo
`feed`.

Esto funciona porque el HTML del perfil **sí** trae `webapp.user-detail` en su bloque
de rehidratación, y sirve para validar el handle antes de guardarlo.

## De dónde salen los vídeos

TikTok no tiene búsqueda programática: `/tag/`, `/search` y `/discover/` devuelven
200 pero **sin un solo vídeo** (van por XHR firmado detrás de captcha), y los
buscadores externos bloquean el scraping (DuckDuckGo responde 202/anomaly, Bing no da
orgánicos).

La vía que sí funciona es el **reproductor incrustable**:

| Endpoint | Devuelve |
|----------|----------|
| `/embed/tag/<hashtag>` | 6-10 vídeos actuales del hashtag |
| `/embed/@<handle>` | ~13 vídeos de la cuenta |
| `/oembed?url=…` | Título y autor de una URL concreta |

El embed sirve los vídeos en su estado de rehidratación, con autor y descripción, sin
firma ni captcha. No pagina (`page`, `cursor` y `offset` se ignoran), así que cada
petición da una tanda; como la tanda rota con el tiempo, repetir el descubrimiento más
adelante trae vídeos nuevos.

Un hashtag que no existe devuelve **404**, y eso se aprovecha para validar: al
configurar hashtags, los que no tengan contenido embeddable se descartan en el momento
en vez de acabar en una parrilla vacía. Así se cayeron `#humornegro` y `#foodtok`,
que parecen plausibles pero TikTok no sirve.

### Por qué el hook no descubre nada

Todo el descubrimiento ocurre en el CLI, nunca en el hook. El hook solo lee el pool ya
cacheado, así que **no hace ni una llamada de red**: es instantáneo (~45 ms, todo
arranque de Python) y no puede fallar por red ni bloquear a Claude.

Para que el pool no se quede corto sin que tengas que acordarte, el hook mira su
tamaño y, si baja de `min_pool`, lanza el descubrimiento **en un proceso desacoplado**
y sigue a lo suyo: el mensaje de ese turno se emite con lo que ya había y el pool
aparece repuesto para el siguiente. Hay un cooldown de 6 h por tema para no repetir el
intento en cada mensaje.

## Configuración

`~/.claude/tiktok-reply.json`:

```json
{
  "enabled": true,
  "mode": "hybrid",
  "prefix": "🎬",
  "topic": "gatos",
  "no_repeat": 10,
  "topics": {
    "gatos": {
      "hashtags": ["gatos", "gatitos", "catsoftiktok"],
      "authors": [{ "handle": "usuario", "nickname": "Nombre público" }],
      "videos": [
        {
          "url": "https://www.tiktok.com/@usuario/video/7311…",
          "title": "Título real vía oembed",
          "author": "@usuario",
          "nickname": "Nombre público"
        }
      ]
    }
  }
}
```

| Clave | Significado |
|-------|-------------|
| `enabled` | `false` silencia el hook conservando la config. |
| `mode` | `hybrid`, `pool` o `feed`. |
| `prefix` | Emoji o texto delante del enlace. |
| `topic` | Tema activo (lo pisa la env var `TIKTOK_TOPIC`). |
| `no_repeat` | Cuántos enlaces recientes se evitan antes de repetir. Nunca sale el mismo dos veces seguidas mientras haya ≥2 candidatos. |
| `min_pool` | Si el pool baja de aquí, el hook repone en segundo plano. `0` lo desactiva. |
| `pool_cap` | Tope de vídeos por tema; al pasarse se descartan los más antiguos. |

El historial anti-repetición vive aparte, en `~/.claude/tiktok-reply.state.json`, para
no ensuciar la config. Ambos ficheros se escriben de forma atómica.

## CLI directo

El comando `/tiktok-topic` es una capa sobre `plugins/tiktok-reply/tiktok_cli.py`,
que puedes usar a mano:

```bash
tiktok_cli.py show
tiktok_cli.py set humor
tiktok_cli.py hashtags humor humorespanol comedia parati
tiktok_cli.py authors humor @handle [@handle...]   # valida el perfil
tiktok_cli.py discover [tema]               # llena el pool desde tags y perfiles
tiktok_cli.py add humor <url> [url...]     # valida con oembed
tiktok_cli.py remove humor <url>
tiktok_cli.py prune [tema]                 # borra los vídeos ya caídos
tiktok_cli.py mode hybrid | prefix 🎥 | on | off | list | preview 5
```

## Diseño

- **El hook nunca hace red** y siempre sale con código 0: pase lo que pase (config
  corrupta, disco lleno, stdin vacío) no interrumpe a Claude.
- **Solo stdlib de Python 3**, sin dependencias que instalar ni actualizar.
- **`add` y `authors` no se fían de nadie**: toda URL pasa por el `oembed` oficial y
  todo handle por el perfil real, así que un ID inventado, un vídeo borrado o un typo
  en el handle se descartan en el momento y jamás llegan al chat.
- **Cuando el vídeo no tiene caption** (solo `#fy #viral #foryou…`, muy común), la
  etiqueta del enlace pasa a ser el nombre del autor: un enlace que dice
  «Maroi (@maroi700)» informa más que uno que repite doce hashtags genéricos.

## Licencia

MIT
