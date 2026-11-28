"""!max help: lista (o detalla) todos los comandos de MaxIA que funcionan en Maxenger, armada con los comandos reales cargados."""
from .comun import *
from .argumentos import uso_comando

EXTRAS = {   # comandos propios del puente (no son comandos de Discord)
    "Música (en tu sala de voz)": [
        ("play <canción o enlace>", "Pone música en la sala de voz donde estás (alias: p)"),
        ("skip", "Salta la canción"), ("pause / resume", "Pausa o continúa"),
        ("queue", "Ver la fila"), ("np", "Qué suena ahora"), ("stop", "Para y sale de la sala")],
    "Cuenta": [("vincular", "Une tu cuenta de Maxenger con la de Discord (misma memoria de la IA)"),
               ("desvincular", "Quita el vínculo")],
}
OCULTOS = {"help", "ayuda", "jishaku", "jsk"}


def _desc(cmd, largo=False):
    d = (cmd.help or cmd.description or "").strip().split("\n")[0]
    return d if largo or len(d) <= 90 else d[:87] + "..."


def _todos(bot, compatible):
    for cmd in sorted(bot.commands, key=lambda c: c.name):
        if cmd.hidden or cmd.name in OCULTOS or not compatible(cmd): continue
        yield cmd


def ayuda_general(bot, compatible):
    por_cog = {}
    for cmd in _todos(bot, compatible):
        por_cog.setdefault(cmd.cog_name or "Otros", []).append(cmd)
    embeds = []
    for cog, cmds in sorted(por_cog.items()):
        lineas = []
        for c in cmds:
            alias = f" _(alias: {', '.join(c.aliases)})_" if c.aliases else ""
            subs = f" · subcomandos: {', '.join(sorted(s.name for s in c.commands if not s.hidden))}" if isinstance(c, commands.Group) and c.commands else ""
            lineas.append(f"**!max {c.name}**{alias} — {_desc(c) or 'sin descripción'}{subs}")
        embeds.append(Embed_ayuda(cog, lineas))
    for nombre, items in EXTRAS.items():
        embeds.append(Embed_ayuda(nombre, [f"**!max {u}** — {d}" for u, d in items]))
    return embeds


def Embed_ayuda(titulo, lineas):
    texto = "\n".join(lineas)
    while len(texto) > 3900:                       # un embed no pasa de 4096 caracteres
        lineas = lineas[:-1]; texto = "\n".join(lineas) + "\n…"
    return discord.Embed(title=titulo, description=texto, color=0x5865F2)


def ayuda_comando(bot, compatible, nombre):
    cmd = bot.get_command(nombre.lower().split()[0] if nombre.split() else "")
    for extra in nombre.lower().split()[1:]:
        cmd = cmd.get_command(extra) if isinstance(cmd, commands.Group) else None
    if cmd is None or cmd.hidden or cmd.name in OCULTOS or not compatible(cmd): return None
    e = discord.Embed(title=f"!max {cmd.qualified_name}", description=_desc(cmd, True) or "Sin descripción.", color=0x5865F2)
    e.add_field(name="Uso", value=f"`{uso_comando(cmd)}`", inline=False)
    if cmd.aliases: e.add_field(name="Alias", value=", ".join(cmd.aliases), inline=False)
    if isinstance(cmd, commands.Group) and cmd.commands:
        e.add_field(name="Subcomandos", value=", ".join(f"`{s.name}`" for s in sorted(cmd.commands, key=lambda s: s.name) if not s.hidden), inline=False)
    return e
