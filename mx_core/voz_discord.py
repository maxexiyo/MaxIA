"""Imita lo que usan los cogs de Discord para hablar en voz (VoiceChannel.connect, VoiceClient.play...) sobre las salas de voz de Maxenger.
Así el lector de mensajes (TTS) y cualquier otro cog que use discord.AudioSource funcionan igual en Maxenger."""
from .comun import *
from .voz import BYTES_FRAME

LLENO = BYTES_FRAME * 60       # ~1.2 s de audio por delante: no se manda más hasta que se vaya gastando


class MxVoiceChannel:
    """Sala de voz de Maxenger (donde está una persona o el bot)."""
    def __init__(self, bridge, guild, conv, nombre=None):
        self._bridge, self.guild, self._conv = bridge, guild, int(conv)
        self.id = MX_OFFSET + self._conv
        self.name = nombre or f"sala{self._conv}"
        self.mention = f"🔊 {self.name}"
        self.members = []
        self.bitrate, self.user_limit = 64000, 0
    def __eq__(self, o): return isinstance(o, MxVoiceChannel) and o._conv == self._conv
    def __hash__(self): return hash(("mxvc", self._conv))
    async def connect(self, **kw):
        return await self._bridge.conectar_voz(self.guild, self._conv)


class MxVoiceClient:
    """El bot dentro de una sala de voz de Maxenger, con la forma de discord.VoiceClient."""
    def __init__(self, bridge, guild, sala):
        self._bridge, self.guild, self.sala = bridge, guild, sala
        self._tarea = None
        self._pausado = False

    @property
    def channel(self): return MxVoiceChannel(self._bridge, self.guild, self.sala.conv)
    @property
    def user(self): return self.guild.me
    def is_connected(self): return not self.sala.cerrada and self._bridge.sala is self.sala
    def is_playing(self): return self._tarea is not None and not self._tarea.done() and not self._pausado
    def is_paused(self): return self._tarea is not None and not self._tarea.done() and self._pausado

    def play(self, source, *, after=None, **kw):
        if not self.is_connected(): raise discord.ClientException("Not connected to voice.")
        if self._tarea is not None and not self._tarea.done(): raise discord.ClientException("Already playing audio.")
        self._pausado = False
        self._tarea = asyncio.create_task(self._bombear(source, after))

    async def _bombear(self, source, after):
        """Pasa el audio (frames PCM de 20 ms de la fuente) a la pista WebRTC de la sala."""
        pista, error = self.sala.pista, None
        try:
            while self.is_connected():
                if self._pausado or len(pista._buf) > LLENO:
                    await asyncio.sleep(0.02)
                    continue
                datos = await asyncio.to_thread(source.read)
                if not datos: break
                if len(datos) < BYTES_FRAME: datos += bytes(BYTES_FRAME - len(datos))
                pista.alimentar(datos)
            while pista._buf and self.is_connected():      # deja que suene lo que ya está en cola
                await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            error = e
        finally:
            try: source.cleanup()
            except Exception: pass
            if after:
                try: after(error)
                except Exception as e: logger.warning(f"[Maxenger] 'after' de voz falló: {e!r}")

    def stop(self):
        if self._tarea is not None and not self._tarea.done(): self._tarea.cancel()
        self.sala.pista._buf.clear()
    def pause(self): self._pausado = True
    def resume(self): self._pausado = False

    async def disconnect(self, *, force=False):
        self.stop()
        await self._bridge._cerrar_sala()

    async def move_to(self, canal):
        self.stop()
        return await canal.connect()
