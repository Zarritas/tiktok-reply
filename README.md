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
/tiktok-topic buscar programacion    # busca vídeos concretos y llena el pool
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
| `hybrid` (por defecto) | Un vídeo concreto del pool del tema; si ese tema no tiene pool, el feed del hashtag. Nunca se queda sin nada que enlazar. |
| `pool` | Solo vídeos concretos curados. Si el pool está vacío, el hook no dice nada. |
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
de rehidratación — al contrario que el de `/tag/`, que no incluye ni un vídeo. Es la
única cosa que TikTok deja leer sin firmar peticiones, y da para validar handles.

### Por qué existe el pool

TikTok no ofrece búsqueda programática: el HTML de `/tag/` y `/search` no trae los
vídeos (van por XHR firmado detrás de captcha) y los buscadores bloquean el scraping.
Lo que **sí** funciona es el `oembed` oficial, que valida una URL concreta y devuelve
su título y autor reales.

De ahí el reparto de trabajo: `/tiktok-topic buscar <tema>` descubre URLs con
WebSearch y las valida contra `oembed`, cacheando título y autor en la config. El
hook solo lee ese cache — **no hace ni una llamada de red**, por lo que es
instantáneo (~45 ms, todo arranque de Python) y no puede fallar por red ni bloquear
a Claude.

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
