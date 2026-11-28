"""Archivos: subir los que manda MaxIA (REST /uploads) y leer los que mandan en Maxenger (REST /media)."""
from .comun import *

try:
    import aiohttp
except ImportError:      # python-socketio ya lo trae; por si acaso
    aiohttp = None

SUBIDA_MAX_ESPERA = 60    # segundos esperando a que Maxenger procese un archivo grande


def _bytes_de(f):
    """Contenido de un discord.File (de ruta o de memoria)."""
    fp = f.fp
    try: fp.seek(0)
    except Exception: pass
    return fp.read()


async def subir_archivo(bridge, f):
    """Sube un discord.File a Maxenger con el token del bot y devuelve el id para `attachment_ids` (o lanza RuntimeError)."""
    if aiohttp is None: raise RuntimeError("falta aiohttp")
    datos = await asyncio.to_thread(_bytes_de, f)
    nombre = str(getattr(f, "filename", None) or "archivo")
    cab = {"Authorization": f"Bearer {bridge.token}", "Content-Type": "application/octet-stream", "X-File-Name": quote(nombre)}
    base = bridge.url + "/api/bot/v1"
    async with aiohttp.ClientSession() as s:
        async with s.post(base + "/uploads", data=datos, headers=cab) as r:
            j = await r.json(content_type=None)
            if r.status >= 300: raise RuntimeError((j or {}).get("error") or f"no se pudo subir {nombre}")
        for _ in range(SUBIDA_MAX_ESPERA):
            if j.get("status") == "ready": return int(j["id"])
            if j.get("status") == "failed": raise RuntimeError(f"Maxenger no pudo procesar {nombre}")
            await asyncio.sleep(1)
            async with s.get(f"{base}/uploads/{j['id']}", headers={"Authorization": cab["Authorization"]}) as r2:
                j["status"] = ((await r2.json(content_type=None)) or {}).get("status")
    raise RuntimeError(f"{nombre} tardó demasiado en procesarse")


async def subir_varios(bridge, archivos):
    """-> (ids, spoilers, errores). Los que fallan no impiden mandar el resto."""
    ids, spoilers, errores = [], [], []
    for f in list(archivos)[:10]:
        try:
            i = await subir_archivo(bridge, f)
            ids.append(i)
            if getattr(f, "spoiler", False): spoilers.append(i)
        except Exception as e:
            errores.append(str(e)[:150])
    return ids, spoilers, errores


class MxAttachment:
    """Archivo que alguien mandó en Maxenger, con lo mismo que usa MaxIA de discord.Attachment (read, save, content_type...)."""
    width = height = None
    description = None
    ephemeral = False

    def __init__(self, bridge, d):
        self._bridge = bridge
        self._mx_id = int(d.get("id") or 0)
        self.id = MX_OFFSET + self._mx_id
        self.filename = d.get("name") or f"archivo{self._mx_id}"
        self.content_type = d.get("mime") or None
        self.size = int(d.get("size") or 0)
        self.duration = (d.get("duration_ms") or 0) / 1000 or None
        self._spoiler = bool(d.get("spoiler"))
        self.url = self.proxy_url = f"{bridge.url}/api/bot/v1/media/{self._mx_id}"
        self.kind = d.get("kind")

    def is_spoiler(self): return self._spoiler
    def is_voice_message(self): return self.kind == "voice"

    async def read(self, *, use_cached=False):
        if aiohttp is None: raise RuntimeError("falta aiohttp")
        async with aiohttp.ClientSession() as s:
            async with s.get(self.url, headers={"Authorization": f"Bearer {self._bridge.token}"}) as r:
                if r.status >= 300: raise RuntimeError(f"no pude descargar {self.filename} (HTTP {r.status})")
                return await r.read()

    async def save(self, fp, *, seek_begin=True, use_cached=False):
        datos = await self.read()
        if hasattr(fp, "write"):
            n = fp.write(datos)
            if seek_begin and hasattr(fp, "seek"): fp.seek(0)
            return n
        return await asyncio.to_thread(Path(fp).write_bytes, datos)

    async def to_file(self, *, filename=None, spoiler=False, **kw):
        return discord.File(io.BytesIO(await self.read()), filename=filename or self.filename, spoiler=spoiler or self._spoiler)

    def __repr__(self): return f"<MxAttachment {self.filename!r}>"
