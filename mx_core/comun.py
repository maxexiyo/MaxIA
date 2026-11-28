"""
Puente Maxenger <-> MaxIA.

Conecta a MaxIA con Maxenger (chat-web) por Socket.IO (namespace /bots) SIN tocar el código de la IA:
cada mensaje de Maxenger se convierte en un "mensaje falso" (igual que hace slash_adapter.py con los /slash)
y se le entrega al mismo process_ai_request / a los mismos comandos que ya usas en Discord.

Como está en cogs/, main.py lo carga solo. Variables en el .env:
    MAXENGER_URL=https://maxenger.dpdns.org
    MAXENGER_TOKEN=mxb_...            (el token que te dio Maxenger al crear el bot)
Si falta alguna, el puente se queda apagado y el bot de Discord funciona como siempre.
"""
import asyncio
import functools
import inspect
import io
import json
import logging
import os
import re
import subprocess
import sys
import time
import types
import typing
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from types import SimpleNamespace

import discord
from discord import app_commands
from discord.ext import commands

try:
    import socketio
except ImportError:
    print("📦 Dependencia no encontrada: python-socketio. Instalando...")
    _pkgs = ["python-socketio[asyncio_client]", "aiohttp"]
    try:
        subprocess.check_call([sys.executable, "-m", "pip", "install", *_pkgs, "--break-system-packages"])
    except subprocess.CalledProcessError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", *_pkgs])
    import socketio
    print("✅ python-socketio instalado correctamente.")

logger = logging.getLogger("maxenger")

# Los ids de Maxenger son números chicos (1, 2, 3...). Se les suma esto para que NUNCA choquen con un id
# de Discord (los snowflakes de Discord son ~1e18) en la memoria, perfiles e historial de la IA.
MX_OFFSET = 9_000_000_000_000_000_000
NS = "/bots"
MAX_BODY = 7500  # Maxenger acepta 8000 caracteres por mensaje
SOLO_DISCORD = "Ese comando solo funciona en Discord por ahora :v"
SIN_PERMISO = "🔒 No tienes permiso para usar ese comando."
PROPIOS = {"vincular", "desvincular"}
# Comandos que NO se exponen en Maxenger (separados por coma en el .env: MAXENGER_BLOQUEADOS=musica,play,skip)
BLOQUEADOS = {"jishaku", "jsk"} | {x.strip().lower() for x in (os.getenv("MAXENGER_BLOQUEADOS") or "").split(",") if x.strip()}
RE_NOMBRE_CMD = re.compile(r"^[a-z0-9_\-áéíóúüñ]{1,32}$")   # lo que acepta Maxenger como nombre de comando
RE_MENCION = re.compile(r"^<@!?(\d+)>$")


def embed_a_texto(e) -> str:
    partes = []
    autor = getattr(getattr(e, "author", None), "name", None)
    if autor: partes.append(f"_{autor}_")
    if getattr(e, "title", None): partes.append(f"**{e.title}**")
    if getattr(e, "description", None): partes.append(str(e.description))
    for f in getattr(e, "fields", []) or []:
        partes.append(f"**{f.name}**\n{f.value}")
    pie = getattr(getattr(e, "footer", None), "text", None)
    if pie: partes.append(f"_{pie}_")
    return "\n".join(partes)


RE_EMOJI_DC = re.compile(r"<a?:([A-Za-z0-9_]{2,32}):\d+>")


def _sin_emojis_dc(x):
    """Los emojis personalizados de Discord (<:nombre:id>) no existen en Maxenger: quedan como :nombre:."""
    if isinstance(x, str): return RE_EMOJI_DC.sub(r":\1:", x)
    if isinstance(x, list): return [_sin_emojis_dc(i) for i in x]
    if isinstance(x, dict): return {k: _sin_emojis_dc(v) for k, v in x.items()}
    return x


def embed_a_dict(e):
    """discord.Embed -> dict que entiende Maxenger (el servidor lo limpia y valida otra vez)."""
    try: d = e.to_dict()
    except Exception: return None
    d = {k: d[k] for k in ("title", "description", "url", "color", "timestamp", "fields", "author", "footer", "thumbnail", "image") if d.get(k) is not None}
    for k in ("thumbnail", "image"):                       # attachment://archivo.png no existe aquí: solo URLs http(s)
        if k in d and not str(d[k].get("url", "")).startswith("http"): d.pop(k)
    return _sin_emojis_dc(d) or None


def trocear(texto: str, n: int = MAX_BODY):
    trozos = []
    while len(texto) > n:
        corte = texto.rfind("\n", 0, n)
        if corte < n // 2: corte = n
        trozos.append(texto[:corte])
        texto = texto[corte:].lstrip("\n")
    if texto.strip(): trozos.append(texto)
    return trozos


