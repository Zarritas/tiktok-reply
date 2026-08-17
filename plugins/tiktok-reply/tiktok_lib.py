#!/usr/bin/env python3
"""Lógica compartida entre el Stop hook y el CLI de configuración.

Solo stdlib. Ninguna función de este módulo lanza excepciones hacia el hook:
el hook envuelve todo y sale con 0 pase lo que pase.
"""
from __future__ import annotations

import json
import os
import random
import re
import tempfile
import unicodedata
import urllib.parse
import urllib.request
from typing import Any

CONFIG_PATH = os.path.expanduser(
    os.environ.get("TIKTOK_REPLY_CONFIG", "~/.claude/tiktok-reply.json")
)
STATE_PATH = os.path.expanduser(
    os.environ.get("TIKTOK_REPLY_STATE", "~/.claude/tiktok-reply.state.json")
)

OEMBED = "https://www.tiktok.com/oembed?url="
EMBED_TAG = "https://www.tiktok.com/embed/tag/{}"
EMBED_USER = "https://www.tiktok.com/embed/@{}"
HTTP_TIMEOUT = 8
EMBED_TIMEOUT = 20
TITLE_MAX = 90

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/121.0 Safari/537.36"
    ),
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
}

# Config de fábrica. Se escribe a disco en el primer `init`/`set`; el hook la usa
# en memoria si el fichero todavía no existe.
DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    "mode": "hybrid",  # hybrid | pool | feed
    "prefix": "🎬",
    "topic": "gatos",
    "no_repeat": 10,
    "min_pool": 15,   # por debajo de esto el hook repone en segundo plano
    "pool_cap": 200,  # tope de vídeos guardados por tema
    "topics": {
        "gatos": {
            "hashtags": ["gatos", "gatosgraciosos", "catsoftiktok", "gatitos"],
            "videos": [],
        },
        "programacion": {
            "hashtags": ["programacion", "devtok", "codingtiktok", "programadores"],
            "videos": [],
        },
        "humor": {
            "hashtags": ["humor", "humorespanol", "comedia", "parati"],
            "videos": [],
        },
        "cocina": {
            "hashtags": ["cocina", "recetas", "recetasfaciles", "foodtok"],
            "videos": [],
        },
    },
}

VIDEO_RE = re.compile(
    r"^https?://(?:www\.)?tiktok\.com/@[\w.\-]+/video/(\d{6,25})", re.I
)
SHORT_RE = re.compile(r"^https?://(?:vm|vt)\.tiktok\.com/[\w]+/?$", re.I)
HANDLE_RE = re.compile(r"^[A-Za-z0-9._]{2,24}$")
PROFILE_RE = re.compile(r"tiktok\.com/@([\w.\-]+)", re.I)


# --------------------------------------------------------------------------- IO


def _atomic_write(path: str, data: dict[str, Any]) -> None:
    """Escribe JSON sin dejar el fichero a medias si algo se cae."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except Exception:
            pass
        raise


def _read_json(path: str) -> dict[str, Any] | None:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def load_config() -> dict[str, Any]:
    """Config de disco fusionada sobre los defaults (claves ausentes = default)."""
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))  # copia profunda
    disk = _read_json(CONFIG_PATH)
    if disk:
        for key, value in disk.items():
            if key == "topics" and isinstance(value, dict):
                cfg["topics"].update(value)
            else:
                cfg[key] = value
    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    _atomic_write(CONFIG_PATH, cfg)


def load_state() -> dict[str, Any]:
    return _read_json(STATE_PATH) or {"recent": []}


def save_state(state: dict[str, Any]) -> None:
    _atomic_write(STATE_PATH, state)


# ---------------------------------------------------------------------- helpers


def slugify(text: str) -> str:
    """`Gatos Graciosos!` -> `gatosgraciosos` (los tags de TikTok son alfanuméricos)."""
    text = unicodedata.normalize("NFKD", str(text))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^0-9a-zA-Z_]+", "", text).lower()


def clean_title(title: str) -> str:
    """Aplana el título para que quepa en un link markdown de una línea."""
    title = re.sub(r"\s+", " ", str(title)).strip()
    title = title.replace("[", "(").replace("]", ")")
    if len(title) > TITLE_MAX:
        title = title[: TITLE_MAX - 1].rstrip() + "…"
    return title or "TikTok"


def normalize_handle(raw: str) -> str:
    """`@Maroi700`, `https://www.tiktok.com/@maroi700?x=1` -> `maroi700`."""
    raw = str(raw).strip()
    match = PROFILE_RE.search(raw)
    if match:
        raw = match.group(1)
    raw = raw.lstrip("@").split("?")[0].split("/")[0].strip()
    return raw if HANDLE_RE.match(raw) else ""


def author_items(entry: dict[str, Any]) -> list[dict[str, str]]:
    """Normaliza `authors`, que admite dicts {handle,nickname} o strings sueltos."""
    items: list[dict[str, str]] = []
    for author in entry.get("authors") or []:
        if isinstance(author, dict):
            handle = normalize_handle(author.get("handle") or "")
            nickname = str(author.get("nickname") or "").strip()
        else:
            handle, nickname = normalize_handle(author), ""
        if handle:
            items.append({"handle": handle, "nickname": nickname})
    return items


def is_tags_only(title: str) -> bool:
    """True si el título no tiene texto propio, solo hashtags y menciones.

    Muchas cuentas publican sin caption («#fy #foryou #viral …»); usar eso como
    etiqueta del enlace no dice nada, así que se prefiere el nombre del autor.
    """
    rest = re.sub(r"#[^\s#@]+", " ", str(title)).strip()
    if not rest:
        return True
    # Las menciones llevan el nickname con espacios («@Mire Mire 007»), así que no
    # se pueden recortar token a token: si tras los hashtags lo primero es una
    # mención, se asume que el resto de la cola son menciones.
    if rest.startswith("@"):
        return True
    return len(re.sub(r"[^0-9A-Za-zÀ-ÿ]+", "", rest)) < 3


def active_topic(cfg: dict[str, Any]) -> str:
    """Tema efectivo: env var TIKTOK_TOPIC (override por sesión) → config."""
    env = os.environ.get("TIKTOK_TOPIC", "").strip()
    if env:
        return env
    return str(cfg.get("topic") or "").strip()


def topic_entry(cfg: dict[str, Any], topic: str) -> dict[str, Any]:
    """Devuelve la entrada del tema; si no está declarado, la deriva del nombre."""
    topics = cfg.get("topics") or {}
    entry = topics.get(topic)
    if isinstance(entry, dict):
        return entry
    # Tema libre no declarado: el propio nombre hace de hashtag.
    return {"hashtags": [t for t in [slugify(topic)] if t], "videos": [], "authors": []}


# ------------------------------------------------------------------- selección


def _pick_unseen(items: list[Any], recent: list[str], key) -> Any | None:
    """Elige al azar evitando lo ya mostrado.

    Si todo está visto (pool más pequeño que `no_repeat`) vuelve a permitir
    repeticiones, pero nunca el último mostrado: así no salen dos iguales
    seguidos cuando hay al menos dos candidatos.
    """
    if not items:
        return None
    fresh = [i for i in items if key(i) not in recent]
    if fresh:
        return random.choice(fresh)
    last = recent[-1] if recent else None
    not_last = [i for i in items if key(i) != last]
    return random.choice(not_last or items)


def pick_link(cfg: dict[str, Any], state: dict[str, Any]) -> tuple[str, str] | None:
    """Devuelve (texto_markdown, clave_para_historial) o None si no hay nada.

    Ruta pool: vídeo concreto con título y autor cacheados (cero red).
    Ruta feed: perfil de creador o hashtag del tema (cero red, nunca falla).
    """
    topic = active_topic(cfg)
    if not topic:
        return None

    entry = topic_entry(cfg, topic)
    mode = str(cfg.get("mode") or "hybrid").lower()
    recent = [str(x) for x in (state.get("recent") or [])]

    if mode in ("hybrid", "pool"):
        videos = [
            v for v in (entry.get("videos") or [])
            if isinstance(v, dict) and v.get("url")
        ]
        chosen = _pick_unseen(videos, recent, key=lambda v: str(v.get("url")))
        if chosen:
            url = str(chosen["url"])
            title = clean_title(chosen.get("title") or "TikTok")
            author = str(chosen.get("author") or "").strip()
            nickname = str(chosen.get("nickname") or "").strip()
            if not nickname and author:
                # El embed no trae el nombre público, pero puede estar cacheado en
                # los perfiles del tema: se reutiliza para no mostrar solo el handle.
                handle = author.lstrip("@").lower()
                nickname = next(
                    (a["nickname"] for a in author_items(entry)
                     if a["handle"].lower() == handle and a["nickname"]),
                    "",
                )
            if is_tags_only(title):
                # Sin caption real: el nombre del autor informa más que los tags.
                label = f"{nickname} ({author})" if nickname and author else (author or title)
            else:
                label = f"{title} — {author}" if author else title
            return f"[{label}]({url})", url
        if mode == "pool":
            return None  # pool vacío y el usuario pidió solo-pool

    # Ruta feed: perfiles de creador y hashtags compiten en la misma rotación.
    feed: list[tuple[str, str]] = []  # (clave_historial, markdown)
    for author in author_items(entry):
        handle = author["handle"]
        nickname = author["nickname"]
        label = f"{nickname} (@{handle})" if nickname else f"@{handle}"
        feed.append((f"@{handle}", f"[{label}](https://www.tiktok.com/@{handle})"))

    for tag in [slugify(h) for h in (entry.get("hashtags") or [])]:
        if tag:
            url = f"https://www.tiktok.com/tag/{urllib.parse.quote(tag)}"
            feed.append((f"#{tag}", f"[#{tag}]({url})"))

    if not feed:
        tag = slugify(topic)
        if not tag:
            return None
        url = f"https://www.tiktok.com/tag/{urllib.parse.quote(tag)}"
        feed.append((f"#{tag}", f"[#{tag}]({url})"))

    chosen = _pick_unseen(feed, recent, key=lambda item: item[0])
    return (chosen[1], chosen[0]) if chosen else None


def remember(state: dict[str, Any], key: str, limit: int) -> dict[str, Any]:
    recent = [str(x) for x in (state.get("recent") or []) if str(x) != key]
    recent.append(key)
    if limit > 0:
        recent = recent[-limit:]
    state["recent"] = recent
    return state


# ---------------------------------------------------------------------- oembed


def normalize_url(url: str) -> str:
    """Quita query/fragment de tracking de una URL de vídeo."""
    url = str(url).strip()
    match = VIDEO_RE.match(url)
    if match:
        return match.group(0)
    return url.split("?")[0].split("#")[0]


def resolve_video(url: str) -> dict[str, Any] | None:
    """Valida una URL de TikTok contra oembed y devuelve {url,title,author}.

    None = la URL no existe, es privada o no es un vídeo. Se usa solo desde el
    CLI (al añadir o depurar el pool), nunca desde el hook.
    """
    url = normalize_url(url)
    if not (VIDEO_RE.match(url) or SHORT_RE.match(url)):
        return None
    try:
        req = urllib.request.Request(
            OEMBED + urllib.parse.quote(url, safe=""),
            headers={"User-Agent": "claude-code-tiktok-reply/1.0"},
        )
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None

    if not isinstance(data, dict) or data.get("type") != "video":
        return None
    author = str(data.get("author_unique_id") or "").strip()
    if not author:
        author_url = str(data.get("author_url") or "")
        author = author_url.rsplit("/@", 1)[-1] if "/@" in author_url else ""
    return {
        "url": url,
        "title": clean_title(data.get("title") or "TikTok"),
        "author": f"@{author}" if author else "",
        "nickname": re.sub(r"\s+", " ", str(data.get("author_name") or "")).strip(),
    }


# ------------------------------------------------------------------- descubrir
#
# El reproductor incrustable (`/embed/tag/<tag>` y `/embed/@handle`) sirve una
# lista de vídeos reales en su estado de rehidratación, sin firma ni captcha —
# al contrario que `/tag/`, `/search` y `/discover/`, que no traen ni un vídeo.
# Es la única vía de descubrimiento programático que funciona, y devuelve entre 6
# y 13 vídeos por petición. No pagina: `page`, `cursor` y `offset` se ignoran.


def _embed_videos(url: str) -> list[dict[str, Any]] | None:
    """Extrae los vídeos de una página de embed.

    None = la página no existe (404: hashtag inexistente o cuenta caída).
    [] = existe pero sin vídeos utilizables.
    """
    try:
        req = urllib.request.Request(url, headers=BROWSER_HEADERS)
        with urllib.request.urlopen(req, timeout=EMBED_TIMEOUT) as resp:
            html = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return None if exc.code in (404, 400) else []
    except Exception:
        return []

    match = re.search(
        r'id="__FRONTITY_CONNECT_STATE__"[^>]*>(.*?)</script>', html, re.S
    )
    if not match:
        return []
    try:
        source = (json.loads(match.group(1)).get("source") or {}).get("data") or {}
    except Exception:
        return []

    videos: list[dict[str, Any]] = []
    for page in source.values():
        if not isinstance(page, dict):
            continue
        for item in page.get("videoList") or []:
            if not isinstance(item, dict) or item.get("privateItem"):
                continue
            handle = normalize_handle(item.get("authorUniqueId") or "")
            video_id = str(item.get("id") or "").strip()
            if not handle or not video_id.isdigit():
                continue
            try:
                plays = int(item.get("playCount") or 0)
            except Exception:
                plays = 0
            videos.append({
                "url": f"https://www.tiktok.com/@{handle}/video/{video_id}",
                "title": clean_title(item.get("desc") or "TikTok"),
                "author": f"@{handle}",
                "nickname": "",
                "plays": plays,
            })
    return videos


def discover_tag(tag: str) -> list[dict[str, Any]] | None:
    """Vídeos actuales de un hashtag. None si el hashtag no existe en TikTok."""
    tag = slugify(tag)
    if not tag:
        return None
    return _embed_videos(EMBED_TAG.format(urllib.parse.quote(tag)))


def discover_author(handle: str) -> list[dict[str, Any]] | None:
    """Vídeos actuales de una cuenta. None si la cuenta no existe."""
    handle = normalize_handle(handle)
    if not handle:
        return None
    return _embed_videos(EMBED_USER.format(urllib.parse.quote(handle)))


def resolve_author(handle: str) -> dict[str, str] | None:
    """Valida un handle de creador y devuelve {handle, nickname} o None.

    El oembed solo cubre vídeos, pero el HTML del perfil sí trae
    `webapp.user-detail` en su bloque de rehidratación (la parrilla de vídeos no,
    esa va por XHR firmado). Con eso basta para confirmar que la cuenta existe y
    para leer su nombre público. Solo se usa desde el CLI, nunca desde el hook.
    """
    handle = normalize_handle(handle)
    if not handle:
        return None
    try:
        req = urllib.request.Request(
            f"https://www.tiktok.com/@{urllib.parse.quote(handle)}",
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/121.0 Safari/537.36"
                ),
                "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
            },
        )
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT + 7) as resp:
            html = resp.read().decode("utf-8", "replace")
    except Exception:
        return None

    match = re.search(
        r'id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', html, re.S
    )
    if not match:
        return None
    try:
        scope = json.loads(match.group(1)).get("__DEFAULT_SCOPE__", {})
        user = (scope.get("webapp.user-detail") or {}).get("userInfo", {}).get("user", {})
    except Exception:
        return None

    unique_id = str(user.get("uniqueId") or "").strip()
    if not unique_id:
        return None
    return {
        "handle": unique_id,
        "nickname": re.sub(r"\s+", " ", str(user.get("nickname") or "")).strip(),
    }
