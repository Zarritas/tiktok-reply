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
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tiktok_lib as lib  # noqa: E402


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
