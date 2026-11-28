"""Acciones (tools) que la IA pide en Maxenger: poner música, ver la fila, controlarla, playlists y transcribir.
En Discord las ejecuta el cog de música con wavelink; en Maxenger se llevan a las salas de voz del puente."""
from .comun import *

CONTROL = {"pausar": "pause", "reanudar": "resume", "saltar": "skip", "anterior": "prev", "detener": "stop", "fila": "queue"}
OK_CORTO = "El propio bot avisa en el chat; confirma MUY corto, sin inventar que funcionó."


def _lista(canciones):
    """El modelo a veces manda la lista como texto o JSON."""
    if isinstance(canciones, str):
        t = canciones.strip()
        try:
            j = json.loads(t)
            canciones = j if isinstance(j, list) else t.splitlines()
        except Exception:
            canciones = t.replace(";", "\n").splitlines()
    canciones = [re.sub(r"^\s*(\d+[.)]|[-•*])\s*", "", str(c)).strip() for c in (canciones or [])]
    return [c for c in canciones if c][:15]


def _sin_voz(msg):
    return (f"{msg.author.display_name} no está en una sala de voz de Maxenger, así que no se hizo nada. "
            "Dile que entre a una y te lo vuelva a pedir.")


async def agregar_canciones(bridge, msg, canciones):
    """Tool agregar_canciones_musica / proponer_playlist."""
    canciones = _lista(canciones)
    if not canciones: return "No hay ninguna canción en la lista."
    if not msg.voz: return _sin_voz(msg)
    for c in canciones:
        await bridge._musica(msg, "play", c)
    return f"Pedí {len(canciones)} canción(es): {', '.join(canciones)}. {OK_CORTO}"


async def accion_ia(bridge, tool, datos, msg, original):
    if tool == "poner_musica":
        consulta = str(datos.get("consulta", "")).strip()
        if not consulta: return "No me dijiste qué canción poner."
        if not msg.voz: return _sin_voz(msg)
        sala = bridge.sala
        if datos.get("saltar_actual") and sala is not None and not sala.cerrada and (sala.actual or sala.cola):
            await sala._siguiente()
        await bridge._musica(msg, "play", consulta)
        return f"Pedí «{consulta}». {OK_CORTO}"
    if tool == "ver_fila_musica":
        sala = bridge.sala
        if sala is None or sala.cerrada or not (sala.actual or sala.cola): return "No hay música ahora: la fila está vacía."
        lineas = ([f"sonando ahora: {sala.actual['titulo']}"] if sala.actual else []) + [f"#{i}: {c['titulo']}" for i, c in enumerate(sala.cola[:20], 1)]
        return "Fila de música:\n" + "\n".join(lineas)
    if tool == "controlar_musica":
        accion = str(datos.get("accion", "")).strip().lower()
        if accion == "radio": return "El modo radio no está disponible en Maxenger todavía."
        mx = CONTROL.get(accion)
        if not mx: return f"Esa acción de música no existe. Las válidas: {', '.join(CONTROL)}."
        await bridge._musica(msg, mx, "")
        return f"Ejecuté '{accion}'. {OK_CORTO}"
    if tool == "proponer_playlist":
        return await agregar_canciones(bridge, msg, datos.get("canciones", []))
    if tool == "transcribir_audio":
        return await original._accion_transcribir(msg)
    return "Esa acción todavía no está disponible en Maxenger."
