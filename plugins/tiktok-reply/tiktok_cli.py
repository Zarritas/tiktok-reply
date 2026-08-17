#!/usr/bin/env python3
"""CLI de configuración de tiktok-reply. Lo invoca el comando /tiktok-topic.

Subcomandos:
  show                          Estado actual (tema, modo, pools, muestra en vivo)
  set <tema>                    Cambia el tema activo (lo crea si no existe)
  hashtags <tema> <h1> [h2...]  Define los hashtags de un tema
  authors <tema> <@handle...>   Define los perfiles de creador (valida que existan)
  discover [tema]               Llena el pool con vídeos reales de sus tags/perfiles
  add <tema> <url> [url...]     Añade vídeos al pool (valida con oembed)
  remove <tema> <url> [url...]  Quita vídeos del pool
  prune [tema]                  Elimina del pool los vídeos ya caídos
  mode <hybrid|pool|feed>       Cambia la estrategia de enlace
  prefix <emoji>                Cambia el emoji del mensaje
  on | off                      Activa / desactiva el hook
  list                          Lista los temas configurados
  preview [n]                   Simula n mensajes sin tocar el historial

Salida pensada para que Claude la lea y la resuma al usuario.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tiktok_lib as lib  # noqa: E402


def out(msg: str = "") -> None:
    print(msg)


def die(msg: str, code: int = 1) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(code)


def ensure_topic(cfg: dict, topic: str) -> dict:
    topics = cfg.setdefault("topics", {})
    entry = topics.get(topic)
    if not isinstance(entry, dict):
        entry = {"hashtags": [t for t in [lib.slugify(topic)] if t], "videos": []}
        topics[topic] = entry
    entry.setdefault("hashtags", [])
    entry.setdefault("videos", [])
    entry.setdefault("authors", [])
    return entry


def describe_entry(entry: dict) -> str:
    """Resumen de una línea de lo que un tema puede enlazar."""
    parts = [f"@{a['handle']}" for a in lib.author_items(entry)]
    parts += ["#" + lib.slugify(h) for h in (entry.get("hashtags") or []) if lib.slugify(h)]
    return ", ".join(parts) or "(nada)"


# ------------------------------------------------------------------ subcomandos


def cmd_show(cfg: dict, _args: list[str]) -> None:
    topic = lib.active_topic(cfg)
    entry = lib.topic_entry(cfg, topic)
    env_override = os.environ.get("TIKTOK_TOPIC", "").strip()

    out(f"config      : {lib.CONFIG_PATH}"
        f"{'' if os.path.exists(lib.CONFIG_PATH) else '  (aún no existe, usando defaults)'}")
    out(f"hook activo : {'sí' if cfg.get('enabled', True) else 'no'}")
    out(f"tema activo : {topic or '(ninguno)'}"
        f"{'  [forzado por TIKTOK_TOPIC]' if env_override else ''}")
    out(f"modo        : {cfg.get('mode', 'hybrid')}")
    out(f"prefijo     : {cfg.get('prefix', '🎬')}")
    out(f"no_repeat   : {cfg.get('no_repeat', 10)}")
    authors = lib.author_items(entry)
    out(f"perfiles    : {', '.join('@' + a['handle'] for a in authors) or '(ninguno)'}")
    out(f"hashtags    : {', '.join('#' + lib.slugify(h) for h in entry.get('hashtags') or []) or '(ninguno)'}")
    out(f"pool        : {len(entry.get('videos') or [])} vídeo(s) curados para «{topic}»")
    out()
    out("temas configurados:")
    for name, data in sorted((cfg.get("topics") or {}).items()):
        mark = "→" if name == topic else " "
        out(f"  {mark} {name:<16} {len(data.get('videos') or []):>3} vídeos   {describe_entry(data)}")
    out()
    sample = lib.pick_link(cfg, lib.load_state())
    out(f"muestra     : {cfg.get('prefix', '🎬')} {sample[0] if sample else '(nada que enlazar)'}")


def cmd_set(cfg: dict, args: list[str]) -> None:
    if not args:
        die("uso: set <tema>")
    topic = " ".join(args).strip()
    entry = ensure_topic(cfg, topic)
    cfg["topic"] = topic
    lib.save_config(cfg)
    out(f"OK tema activo = «{topic}»")
    out(f"   enlaza: {describe_entry(entry)}")

    # Un tema con el pool vacío enlazaría el feed en vez de un vídeo: se llena ya.
    if not entry.get("videos"):
        out()
        cmd_discover(cfg, [topic])
    else:
        out(f"   pool: {len(entry['videos'])} vídeo(s)")


def cmd_hashtags(cfg: dict, args: list[str]) -> None:
    if len(args) < 2:
        die("uso: hashtags <tema> <hashtag> [hashtag...]")
    topic, tags = args[0], args[1:]
    entry = ensure_topic(cfg, topic)

    clean, seen, dead = [], set(), []
    for tag in tags:
        slug = lib.slugify(tag.lstrip("#"))
        if not slug or slug in seen:
            continue
        seen.add(slug)
        # Un hashtag sin contenido embeddable no sirve: ni vídeos ni feed útil.
        found = lib.discover_tag(slug)
        if found is None:
            out(f"  ✗ #{slug}: no existe en TikTok, descartado")
            dead.append(slug)
            continue
        out(f"  ✓ #{slug} ({len(found)} vídeos disponibles)")
        clean.append(slug)

    if not clean:
        die(f"ningún hashtag utilizable ({len(dead)} descartado(s)); no se toca la config")
    entry["hashtags"] = clean
    lib.save_config(cfg)
    out()
    out(f"OK hashtags de «{topic}» = {', '.join('#' + t for t in clean)}"
        f"{f'  ({len(dead)} descartado(s))' if dead else ''}")
    cmd_discover(cfg, [topic])


def merge_videos(entry: dict, found: list[dict], cap: int) -> int:
    """Añade al pool lo que no estuviera ya. Devuelve cuántos entraron."""
    pool = entry["videos"]
    seen = {lib.normalize_url(str(v.get("url"))) for v in pool if isinstance(v, dict)}
    added = 0
    for video in found:
        url = lib.normalize_url(str(video.get("url") or ""))
        if not url or url in seen:
            continue
        seen.add(url)
        pool.append(video)
        added += 1
    if cap > 0 and len(pool) > cap:
        # Al recortar se sacrifican los más antiguos: la cola es la más fresca.
        del pool[: len(pool) - cap]
    return added


def cmd_discover(cfg: dict, args: list[str]) -> None:
    topics = [args[0]] if args else [lib.active_topic(cfg)]
    if not topics or not topics[0]:
        die("uso: discover [tema]")

    try:
        cap = int(cfg.get("pool_cap", 200))
    except Exception:
        cap = 200

    total_added = 0
    for topic in topics:
        entry = ensure_topic(cfg, topic)
        dead_tags = []

        for author in lib.author_items(entry):
            found = lib.discover_author(author["handle"])
            if found is None:
                out(f"  ! @{author['handle']}: no se pudo leer (cuenta caída o bloqueada)")
                continue
            added = merge_videos(entry, found, cap)
            total_added += added
            out(f"  @{author['handle']:<20} {len(found):>3} vistos, +{added} nuevos")

        for raw in list(entry.get("hashtags") or []):
            tag = lib.slugify(raw)
            if not tag:
                continue
            found = lib.discover_tag(tag)
            if found is None:
                out(f"  ✗ #{tag}: no existe en TikTok (se elimina del tema)")
                dead_tags.append(raw)
                continue
            added = merge_videos(entry, found, cap)
            total_added += added
            out(f"  #{tag:<20} {len(found):>3} vistos, +{added} nuevos")

        if dead_tags:
            entry["hashtags"] = [h for h in entry["hashtags"] if h not in dead_tags]
        out(f"  → pool «{topic}»: {len(entry['videos'])} vídeo(s)")

    lib.save_config(cfg)
    out()
    out(f"OK descubrimiento: +{total_added} vídeo(s) nuevos")


def cmd_authors(cfg: dict, args: list[str]) -> None:
    if len(args) < 2:
        die("uso: authors <tema> <@handle> [@handle...]")
    topic, handles = args[0], args[1:]
    entry = ensure_topic(cfg, topic)

    resolved, failed = [], 0
    for raw in handles:
        info = lib.resolve_author(raw)
        if info is None:
            out(f"  ✗ no existe o no se pudo verificar: {raw}")
            failed += 1
            continue
        if any(a["handle"] == info["handle"] for a in resolved):
            continue
        resolved.append(info)
        out(f"  ✓ @{info['handle']}" + (f" — {info['nickname']}" if info["nickname"] else ""))

    if not resolved:
        die(f"ningún perfil válido ({failed} descartado(s)); no se toca la config")
    entry["authors"] = resolved
    lib.save_config(cfg)
    out()
    out(f"OK perfiles de «{topic}» = {', '.join('@' + a['handle'] for a in resolved)}"
        f"{f'  ({failed} descartado(s))' if failed else ''}")
    out()
    cmd_discover(cfg, [topic])


def cmd_add(cfg: dict, args: list[str]) -> None:
    if len(args) < 2:
        die("uso: add <tema> <url> [url...]")
    topic, urls = args[0], args[1:]
    entry = ensure_topic(cfg, topic)
    existing = {str(v.get("url")) for v in entry["videos"] if isinstance(v, dict)}

    added = skipped = failed = 0
    for raw in urls:
        url = lib.normalize_url(raw)
        if url in existing:
            out(f"  = ya estaba: {url}")
            skipped += 1
            continue
        info = lib.resolve_video(url)
        if info is None:
            out(f"  ✗ descartada (no existe, privada o no es un vídeo): {raw}")
            failed += 1
            continue
        if info["url"] in existing:
            out(f"  = ya estaba: {info['url']}")
            skipped += 1
            continue
        entry["videos"].append(info)
        existing.add(info["url"])
        added += 1
        out(f"  ✓ {info['title']} — {info['author'] or '?'}")
        out(f"    {info['url']}")

    if added:
        lib.save_config(cfg)
    out()
    out(f"OK pool «{topic}»: +{added} añadidos, {skipped} repetidos, {failed} descartados "
        f"→ {len(entry['videos'])} vídeo(s) en total")


def cmd_remove(cfg: dict, args: list[str]) -> None:
    if len(args) < 2:
        die("uso: remove <tema> <url> [url...]")
    topic, urls = args[0], args[1:]
    entry = ensure_topic(cfg, topic)
    targets = {lib.normalize_url(u) for u in urls}
    before = len(entry["videos"])
    entry["videos"] = [
        v for v in entry["videos"]
        if not (isinstance(v, dict) and lib.normalize_url(str(v.get("url"))) in targets)
    ]
    lib.save_config(cfg)
    out(f"OK eliminados {before - len(entry['videos'])} de «{topic}» → quedan {len(entry['videos'])}")


def cmd_prune(cfg: dict, args: list[str]) -> None:
    topics = [args[0]] if args else list((cfg.get("topics") or {}).keys())
    total_removed = 0
    for topic in topics:
        entry = ensure_topic(cfg, topic)
        alive = []
        for video in entry["videos"]:
            if not isinstance(video, dict) or not video.get("url"):
                continue
            info = lib.resolve_video(str(video["url"]))
            if info is None:
                out(f"  ✗ caído en «{topic}»: {video.get('title', '?')} — {video['url']}")
                total_removed += 1
            else:
                info.setdefault("author", video.get("author", ""))
                alive.append(info)
        entry["videos"] = alive
    lib.save_config(cfg)
    out(f"OK prune: {total_removed} vídeo(s) caídos eliminados")


def cmd_mode(cfg: dict, args: list[str]) -> None:
    if not args or args[0] not in ("hybrid", "pool", "feed"):
        die("uso: mode <hybrid|pool|feed>")
    cfg["mode"] = args[0]
    lib.save_config(cfg)
    out(f"OK modo = {args[0]}")


def cmd_prefix(cfg: dict, args: list[str]) -> None:
    if not args:
        die("uso: prefix <emoji>")
    cfg["prefix"] = " ".join(args).strip()
    lib.save_config(cfg)
    out(f"OK prefijo = {cfg['prefix']}")


def cmd_on(cfg: dict, _args: list[str]) -> None:
    cfg["enabled"] = True
    lib.save_config(cfg)
    out("OK hook activado")


def cmd_off(cfg: dict, _args: list[str]) -> None:
    cfg["enabled"] = False
    lib.save_config(cfg)
    out("OK hook desactivado (la config se conserva)")


def cmd_list(cfg: dict, _args: list[str]) -> None:
    active = lib.active_topic(cfg)
    for name, data in sorted((cfg.get("topics") or {}).items()):
        mark = "→" if name == active else " "
        out(f"{mark} {name:<16} {len(data.get('videos') or []):>3} vídeos   {describe_entry(data)}")


def cmd_preview(cfg: dict, args: list[str]) -> None:
    try:
        count = max(1, min(20, int(args[0]))) if args else 5
    except Exception:
        count = 5
    state = dict(lib.load_state())
    state["recent"] = list(state.get("recent") or [])
    prefix = cfg.get("prefix", "🎬")
    for _ in range(count):
        picked = lib.pick_link(cfg, state)
        if picked is None:
            out("(nada que enlazar)")
            break
        out(f"{prefix} {picked[0]}")
        lib.remember(state, picked[1], int(cfg.get("no_repeat", 10)))  # solo en memoria


COMMANDS = {
    "show": cmd_show, "set": cmd_set, "hashtags": cmd_hashtags, "add": cmd_add,
    "authors": cmd_authors, "discover": cmd_discover,
    "remove": cmd_remove, "prune": cmd_prune, "mode": cmd_mode, "prefix": cmd_prefix,
    "on": cmd_on, "off": cmd_off, "list": cmd_list, "preview": cmd_preview,
}


def main(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help", "help"):
        out(__doc__ or "")
        return
    name, args = argv[0], argv[1:]
    handler = COMMANDS.get(name)
    if handler is None:
        die(f"subcomando desconocido: {name}. Usa --help.")
    cfg = lib.load_config()
    handler(cfg, args)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
