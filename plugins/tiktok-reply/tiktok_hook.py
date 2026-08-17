#!/usr/bin/env python3
"""Stop hook: enlaza un TikTok de la temática configurada al final de cada respuesta.

Contrato:
  - Lee ~/.claude/tiktok-reply.json (tema activo, hashtags y pool de vídeos).
  - Modo `hybrid`: si el tema tiene vídeos curados saca uno concreto (título y
    autor ya cacheados en la config); si no, enlaza el feed del hashtag.
  - CERO llamadas de red: la resolución vía oembed ocurre al añadir al pool,
    no aquí. El hook es instantáneo y no puede fallar por red.
  - Emite {"systemMessage": "🎬 [...](...)"} -> link clicable en el chat.
  - Cualquier error se traga con exit 0: nunca bloquea ni ensucia a Claude.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tiktok_lib as lib  # noqa: E402

REFILL_COOLDOWN = 6 * 3600  # como mucho un reintento cada 6 h por tema


def maybe_refill(cfg: dict, state: dict, topic: str, entry: dict) -> None:
    """Si el pool va corto, lanza el descubrimiento DESACOPLADO y sigue.

    No espera al hijo ni lee su salida: el mensaje de este turno se emite con lo
    que ya había en el pool. `start_new_session` lo saca del grupo de procesos del
    hook para que sobreviva al fin del turno.
    """
    try:
        min_pool = int(cfg.get("min_pool", 15))
    except Exception:
        min_pool = 15
    if min_pool <= 0 or len(entry.get("videos") or []) >= min_pool:
        return

    last = (state.get("last_refill") or {}).get(topic, 0)
    now = time.time()
    try:
        if now - float(last) < REFILL_COOLDOWN:
            return
    except Exception:
        pass
    state.setdefault("last_refill", {})[topic] = now

    cli = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tiktok_cli.py")
    try:
        subprocess.Popen(
            [sys.executable, cli, "discover", topic],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        pass


def main() -> None:
    # El payload del hook (session_id, transcript_path, stop_hook_active) no se
    # usa, pero hay que consumir stdin para no dejar el pipe a medias.
    try:
        sys.stdin.read()
    except Exception:
        pass

    cfg = lib.load_config()
    if not cfg.get("enabled", True):
        return

    state = lib.load_state()
    topic = lib.active_topic(cfg)
    if topic:
        maybe_refill(cfg, state, topic, lib.topic_entry(cfg, topic))

    picked = lib.pick_link(cfg, state)
    if picked is None:
        return

    text, key = picked
    prefix = str(cfg.get("prefix") or "🎬")

    try:
        limit = int(cfg.get("no_repeat", 10))
    except Exception:
        limit = 10
    try:
        lib.save_state(lib.remember(state, key, limit))
    except Exception:
        pass  # el historial anti-repetición es best-effort

    sys.stdout.write(json.dumps({"systemMessage": f"{prefix} {text}"}))
    sys.stdout.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
