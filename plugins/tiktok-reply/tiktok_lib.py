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
HTTP_TIMEOUT = 8
TITLE_MAX = 90

# Config de fábrica. Se escribe a disco en el primer `init`/`set`; el hook la usa
# en memoria si el fichero todavía no existe.
DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    "mode": "hybrid",  # hybrid | pool | feed
    "prefix": "🎬",
    "topic": "gatos",
    "no_repeat": 10,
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
    return {"hashtags": [t for t in [slugify(topic)] if t], "videos": []}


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
    Ruta feed: enlace al hashtag del tema (cero red, nunca falla).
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
            label = f"{title} — {author}" if author else title
            return f"[{label}]({url})", url
        if mode == "pool":
            return None  # pool vacío y el usuario pidió solo-pool

    hashtags = [h for h in (entry.get("hashtags") or []) if slugify(h)]
    if not hashtags:
        hashtags = [topic]
    tag = slugify(_pick_unseen(hashtags, recent, key=lambda h: f"#{slugify(h)}"))
    if not tag:
        return None
    url = f"https://www.tiktok.com/tag/{urllib.parse.quote(tag)}"
    return f"[#{tag}]({url})", f"#{tag}"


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
    }
