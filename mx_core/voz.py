"""Música en las salas de voz de Maxenger (WebRTC con aiortc + yt-dlp + ffmpeg)."""
from .comun import *

# ---------- Música en las salas de voz de Maxenger (WebRTC con aiortc + yt-dlp + ffmpeg) ----------
# El bot entra a la sala de voz como una persona más (call:join) y manda el audio a cada navegador por WebRTC.
# Mismo protocolo que calls.js del front: quien entra ofrece 4 ranuras [mic, cam, pantalla, audio de pantalla]; el bot solo usa la 0.
def _asegurar(paquetes, modulo):
    try:
        return __import__(modulo)
    except ImportError:
        print(f"📦 Música de Maxenger: instalando {' '.join(paquetes)}...")
        try:
            try: subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", *paquetes, "--break-system-packages"])
            except subprocess.CalledProcessError: subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", *paquetes])
            return __import__(modulo)
        except Exception as e:
            print(f"⚠️ Maxenger: no se pudo instalar {' '.join(paquetes)} ({e}). La música en Maxenger quedará apagada.")
            return None


try:
    import shutil
    from fractions import Fraction
    if _asegurar(["aiortc"], "aiortc") is None: raise ImportError("aiortc")
    import av
    from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
    from aiortc.contrib.media import MediaRelay
    from aiortc.mediastreams import AudioStreamTrack, MediaStreamError
    from aiortc.sdp import candidate_from_sdp
    VOZ_OK = True
    # Camino 1 (principal): el Lavalink propio, que cree estar hablando con un servidor de voz de Discord (musica_core/maxenger_voz.py)
    LAVA_OK = _asegurar(["PyNaCl"], "nacl") is not None
    # Camino 2 (respaldo): yt-dlp + ffmpeg, por si Lavalink no está disponible
    YTDLP_OK = _asegurar(["yt-dlp"], "yt_dlp") is not None
    FFMPEG = shutil.which("ffmpeg")
    if not FFMPEG and YTDLP_OK:
        _im = _asegurar(["imageio-ffmpeg"], "imageio_ffmpeg")
        FFMPEG = _im.get_ffmpeg_exe() if _im else None
    YTDLP_OK = YTDLP_OK and bool(FFMPEG)
except Exception as _e:
    VOZ_OK = LAVA_OK = YTDLP_OK = False
    print(f"⚠️ Maxenger: música apagada ({type(_e).__name__}: {_e})")

SR, MUESTRAS = 48000, 960          # 20 ms de audio por paquete
BYTES_FRAME = MUESTRAS * 4         # 16 bits x 2 canales
MAX_COLA = 50
IDLE_SALIR = 180                   # segundos sin música ni gente antes de salirse de la sala
MUSICA = {"play": "play", "p": "play", "reproducir": "play", "skip": "skip", "saltar": "skip", "next": "skip",
          "stop": "stop", "parar": "stop", "detener": "stop", "leave": "stop", "salir": "stop",
          "pause": "pause", "pausa": "pause", "resume": "resume", "continuar": "resume", "reanudar": "resume",
          "queue": "queue", "cola": "queue", "mfila": "queue", "np": "np", "nowplaying": "np",
          "reanude": "resume", "previous": "prev", "prev": "prev", "anterior": "prev",
          "buscarm": "search", "bsearch": "search", "b": "search", "helpm": "helpm", "ayudam": "helpm"}


def resolver_cancion(consulta):
    """Busca (o lee un enlace) con yt-dlp y devuelve titulo + enlace directo del audio. Bloqueante: correr en un hilo."""
    import yt_dlp
    q = consulta.strip()
    if not re.match(r"https?://", q): q = f"ytsearch1:{q}"
    with yt_dlp.YoutubeDL({"format": "bestaudio/best", "quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True}) as ydl:
        info = ydl.extract_info(q, download=False)
        if info and info.get("entries"):
            info = next((e for e in info["entries"] if e), None)
    if not info or not info.get("url"): raise RuntimeError("sin resultados")
    return {"titulo": info.get("title") or "Sin título", "url": info["url"], "web": info.get("webpage_url") or q,
            "headers": info.get("http_headers") or {}, "duracion": info.get("duration"), "ts": time.time(),
            "autor": info.get("uploader"), "portada": info.get("thumbnail")}


async def buscar_cancion(consulta):
    """Texto -> primero se busca con los nodos de Lavalink de MaxIA (mismo buscador que en Discord, ytmsearch) para saber
    qué canción es; el audio en sí se saca con yt-dlp, porque Lavalink solo entrega audio a Discord. Si Lavalink falla, yt-dlp busca solo."""
    q, titulo, dur = consulta.strip(), None, None
    if not re.match(r"https?://", q):
        try:
            from musica_core.nodos import buscar_tracks_con_fallback
            res = await buscar_tracks_con_fallback(q if re.match(r"^[a-z]{2,4}search:", q, re.I) else f"ytmsearch:{q}")
            pista = (getattr(res, "tracks", None) or res or [None])[0] if res else None
            if pista is not None and getattr(pista, "uri", None):
                q, titulo, dur = pista.uri, pista.title, (pista.length or 0) // 1000
        except Exception as e:
            logger.info(f"[Maxenger] Búsqueda con Lavalink no disponible ({type(e).__name__}); busco con yt-dlp")
    c = await asyncio.get_running_loop().run_in_executor(None, resolver_cancion, q)
    if titulo: c["titulo"] = titulo
    if dur and not c.get("duracion"): c["duracion"] = dur
    return c


def dur_txt(seg):
    return fmt_dur(seg).strip(" ()")


def embed_cancion(cab, c):
    """Tarjeta de canción (como el embed del reproductor en Discord)."""
    e = discord.Embed(title=cab, description=f"**{c['titulo']}**" + (f"\n{c['autor']}" if c.get("autor") else ""), color=0x8B5CFF)
    if str(c.get("web") or "").startswith("http"): e.url = c["web"]
    if c.get("duracion"): e.add_field(name="Duración", value=dur_txt(c["duracion"]), inline=True)
    if c.get("pidio"): e.add_field(name="Pidió", value=c["pidio"], inline=True)
    if str(c.get("portada") or "").startswith("http"): e.set_thumbnail(url=c["portada"])
    return e


def embed_agregada(c, pos):
    e = discord.Embed(title="➕ Canción Agregada a la Fila", description=f"**{c['titulo']}**" + (f"\n{c['autor']}" if c.get("autor") else ""), color=discord.Color.from_rgb(46, 139, 87))
    if str(c.get("web") or "").startswith("http"): e.url = c["web"]
    if c.get("duracion"): e.add_field(name="Duración", value=dur_txt(c["duracion"]), inline=True)
    e.add_field(name="Posición", value=f"#{pos}", inline=True)
    if c.get("pidio"): e.add_field(name="Pedida por", value=c["pidio"], inline=True)
    if str(c.get("portada") or "").startswith("http"): e.set_thumbnail(url=c["portada"])
    return e


def fmt_dur(seg):
    if not seg: return ""
    seg = int(seg)
    return f" ({seg // 3600}:{seg % 3600 // 60:02d}:{seg % 60:02d})" if seg >= 3600 else f" ({seg // 60}:{seg % 60:02d})"


if VOZ_OK:
    class PistaMusica(AudioStreamTrack):
        """Pista de audio permanente: manda la canción actual (ffmpeg -> PCM) o silencio. Cada canción nueva no renegocia nada."""
        def __init__(self):
            super().__init__()
            self._buf, self._proc, self._lector = bytearray(), None, None
            self._eof, self._t0, self._n = False, None, 0
            self.pausado = False
            self.al_terminar = None
            self.externo, self._ultimo = False, 0.0     # externo = el audio llega de Lavalink (ver alimentar)

        @property
        def sonando(self): return self._proc is not None or (self.externo and time.time() - self._ultimo < 1.0)

        def alimentar(self, pcm):
            """Audio ya decodificado (s16 estéreo 48 kHz) que manda el servidor de voz falso."""
            self.externo, self._ultimo = True, time.time()
            self._buf += pcm
            if len(self._buf) > BYTES_FRAME * 100:      # más de 2 s acumulados: se descarta lo más viejo
                del self._buf[:len(self._buf) - BYTES_FRAME * 50]

        async def reproducir(self, url, headers=None):
            await self.detener()
            cmd = [FFMPEG, "-nostdin", "-loglevel", "error"]
            if url.startswith("http"):
                cmd += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
                if headers: cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
            cmd += ["-i", url, "-vn", "-f", "s16le", "-ar", str(SR), "-ac", "2", "pipe:1"]
            self.pausado, self._eof = False, False
            self._proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            self._lector = asyncio.create_task(self._leer(self._proc))

        async def _leer(self, proc):
            try:
                while True:
                    if len(self._buf) > BYTES_FRAME * 150:     # ~3 s de reserva: ffmpeg se frena solo
                        await asyncio.sleep(0.05)
                        continue
                    trozo = await proc.stdout.read(BYTES_FRAME * 10)
                    if not trozo: break
                    if proc is self._proc: self._buf += trozo
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            if proc is self._proc: self._eof = True

        async def detener(self):
            proc, lector = self._proc, self._lector
            self._proc = self._lector = None
            self._buf.clear()
            self._eof = False
            if lector: lector.cancel()
            if proc and proc.returncode is None:
                try: proc.kill()
                except ProcessLookupError: pass
                try: await asyncio.wait_for(proc.wait(), 3)
                except Exception: pass

        async def recv(self):
            if self.readyState != "live": raise MediaStreamError
            if self._t0 is None:
                self._t0, self._n = time.time(), 0
            else:
                self._n += MUESTRAS
                espera = self._t0 + self._n / SR - time.time()
                if espera > 0: await asyncio.sleep(espera)
            datos = None
            if (self._proc is not None or self.externo) and not self.pausado:
                if len(self._buf) >= BYTES_FRAME:
                    datos = bytes(self._buf[:BYTES_FRAME]); del self._buf[:BYTES_FRAME]
                elif self._eof and self._proc is not None:                                # se acabó la canción
                    self._proc = self._lector = None
                    self._buf.clear(); self._eof = False
                    if self.al_terminar: asyncio.create_task(self.al_terminar())
            frame = av.AudioFrame(format="s16", layout="stereo", samples=MUESTRAS)
            frame.planes[0].update(datos or bytes(BYTES_FRAME))
            frame.pts, frame.sample_rate, frame.time_base = self._n, SR, Fraction(1, SR)
            return frame


    class VistaPanel(discord.ui.View):
        """Botones del reproductor: ⏮ ⏯ ⏭ / Ver Fila · Buscar · Permisos."""
        def __init__(self, sala):
            super().__init__(timeout=None)
            S = discord.ButtonStyle
            for cid, etq, emo, est, fila in (("prev", None, "⏮️", S.secondary, 0), ("pp", None, "⏯️", S.primary, 0), ("next", None, "⏭️", S.secondary, 0),
                                             ("fila", "Ver Fila", "📜", S.secondary, 1), ("buscar", "Buscar", "🔎", S.secondary, 1), ("perm", "Permisos", "🔒", S.secondary, 1)):
                b = discord.ui.Button(custom_id="mxm:" + cid, label=etq, emoji=emo, style=est, row=fila)
                b.callback = (lambda it, c=cid: sala.clic(it, c))
                self.add_item(b)

    class ModalBuscar(discord.ui.Modal):
        def __init__(self, sala):
            super().__init__(title="Buscar canción", custom_id="mxm:buscar")
            self.sala = sala
            self.q = discord.ui.TextInput(label="¿Qué quieres escuchar?", custom_id="q", placeholder="nombre o artista", max_length=200)
            self.add_item(self.q)
        async def on_submit(self, it): await self.sala.buscar_ui(it, str(self.q.value))

    class VistaResultados(discord.ui.View):
        def __init__(self, sala, canciones):
            super().__init__(timeout=None)
            self.sala, self.canciones = sala, canciones
            opc = [discord.SelectOption(label=(c["titulo"] or "?")[:100], value=str(i), description=((c.get("autor") or "") + (fmt_dur(c.get("duracion")) or ""))[:100] or None)
                   for i, c in enumerate(canciones)]
            s = discord.ui.Select(custom_id="mxm:pick", placeholder="Elige una canción", options=opc)
            s.callback = self._elegir
            self.add_item(s)
        async def _elegir(self, it):
            idx = int(self.children[0].values[0])
            await self.sala.agregar_ui(it, dict(self.canciones[idx]))

    class VistaFila(discord.ui.View):
        def __init__(self, sala, pag, paginas):
            super().__init__(timeout=None)
            for cid, emo, destino, off in (("fp:a", "◀️", pag - 1, pag <= 0), ("fp:s", "▶️", pag + 1, pag >= paginas - 1)):
                b = discord.ui.Button(custom_id="mxm:" + cid, emoji=emo, disabled=off, style=discord.ButtonStyle.secondary)
                b.callback = (lambda it, d=destino: sala.fila_ui(it, d))
                self.add_item(b)

    class VistaPermisos(discord.ui.View):
        def __init__(self, sala):
            super().__init__(timeout=None)
            for cid, etq, libre in (("permlibre", "🔓 Todos controlan", True), ("permlock", "🔒 Solo yo", False)):
                b = discord.ui.Button(custom_id="mxm:" + cid, label=etq, style=discord.ButtonStyle.success if sala.libre == libre else discord.ButtonStyle.secondary)
                b.callback = (lambda it, v=libre: sala.permisos_ui(it, v))
                self.add_item(b)

    class SalaVoz:
        """El bot dentro de UNA sala de voz: conexiones WebRTC con cada persona, cola y reproducción."""
        def __init__(self, bridge, conv):
            self.b, self.conv = bridge, int(conv)
            self.peers = {}                 # socket_id -> {"pc", "pend": [ice], "ofrece": bool}
            self.pista, self.relay = PistaMusica(), MediaRelay()
            self.pista.al_terminar = self._siguiente
            self.cola, self.actual, self.canal, self.ice = [], None, None, []
            self.cerrada, self._idle = False, None
            self.guild_id = MX_OFFSET + self.conv     # id "de servidor" que ve Lavalink
            self.panel, self._tarea_panel = None, None
            self.historial, self.libre, self.anfitrion = [], True, None
            self._acum, self._t_base = 0.0, None      # posición de reproducción cuando suena por ffmpeg

        @property
        def reproduciendo(self): return self.actual is not None or self.pista.sonando

        # --- entrar / salir ---
        async def unirse(self):
            ack = await self.b.mx_call("call:join", {"conversation_id": self.conv, "state": {"mic": True}})
            if not ack.get("ok"): raise RuntimeError(ack.get("error") or "no se pudo entrar")
            self.ice = ack.get("ice") or []
            for p in ack.get("peers") or []:
                await self._peer(p["socket_id"], ofrece=True)
            self._avisar_idle()

        async def cerrar(self, salir=True):
            if self.cerrada: return
            self.cerrada = True
            if self._idle: self._idle.cancel()
            if self._tarea_panel: self._tarea_panel.cancel()
            await self._quitar_panel()
            self.cola.clear()
            await self.pista.detener()
            self.pista.stop()
            if self.b.motor is not None:
                try: await self.b.motor.detener_sala(self.guild_id)
                except Exception: pass
            for sid in list(self.peers): await self._cerrar_peer(sid)
            if salir and self.b.sio and self.b.sio.connected:
                try: await self.b.sio.emit("call:leave", {}, namespace=NS)
                except Exception: pass

        def _avisar_idle(self):
            """Si no hay música o no queda nadie, se sale a los 3 minutos (se cancela al pedir otra canción)."""
            if self._idle: self._idle.cancel()
            if self.cerrada or (self.reproduciendo and self.peers): return
            self._idle = asyncio.create_task(self._salir_luego())

        async def _salir_luego(self):
            await asyncio.sleep(IDLE_SALIR)
            if self.b.sala is self:
                self.b.sala = None
                await self.cerrar()

        # --- WebRTC ---
        def _config(self):
            servidores = []
            for s in self.ice:
                urls = s.get("urls")
                if urls: servidores.append(RTCIceServer(urls=urls, username=s.get("username"), credential=s.get("credential")))
            return RTCConfiguration(iceServers=servidores)

        async def _peer(self, sid, ofrece):
            if sid in self.peers: return self.peers[sid]
            pc = RTCPeerConnection(self._config())
            peer = {"pc": pc, "pend": [], "ofrece": ofrece}
            self.peers[sid] = peer

            @pc.on("connectionstatechange")
            async def _estado():
                if pc.connectionState in ("failed", "closed") and self.peers.get(sid) is peer:
                    await self._cerrar_peer(sid)

            if ofrece:      # el que entra ofrece las 4 ranuras en el orden que espera el navegador
                pc.addTransceiver(self.relay.subscribe(self.pista), direction="sendonly")
                for tipo in ("video", "video", "audio"): pc.addTransceiver(tipo, direction="inactive")
                await pc.setLocalDescription(await pc.createOffer())
                await self.b.senal(sid, {"description": {"type": pc.localDescription.type, "sdp": pc.localDescription.sdp}})
            return peer

        async def senal(self, sid, d):
            if self.cerrada: return
            peer = self.peers.get(sid)
            if peer is None:
                if not (d.get("description") or {}).get("type") == "offer": return
                peer = await self._peer(sid, ofrece=False)
            pc = peer["pc"]
            if d.get("description"):
                desc = d["description"]
                await pc.setRemoteDescription(RTCSessionDescription(sdp=desc["sdp"], type=desc["type"]))
                if desc["type"] == "offer":
                    for i, t in enumerate(pc.getTransceivers()):
                        if i == 0:
                            t.sender.replaceTrack(self.relay.subscribe(self.pista))
                            t.direction = "sendonly"
                        else:
                            t.direction = "inactive"
                    await pc.setLocalDescription(await pc.createAnswer())
                    await self.b.senal(sid, {"description": {"type": pc.localDescription.type, "sdp": pc.localDescription.sdp}})
                pend, peer["pend"] = peer["pend"], []
                for c in pend: await self._ice(pc, c)
            elif d.get("candidate"):
                if pc.remoteDescription: await self._ice(pc, d["candidate"])
                else: peer["pend"].append(d["candidate"])

        @staticmethod
        async def _ice(pc, c):
            try:
                s = c.get("candidate") or ""
                if not s: return
                cand = candidate_from_sdp(s.split(":", 1)[1] if s.startswith("candidate:") else s)
                cand.sdpMid, cand.sdpMLineIndex = c.get("sdpMid"), c.get("sdpMLineIndex")
                await pc.addIceCandidate(cand)
            except Exception:
                pass        # candidato raro o repetido: no pasa nada

        async def peer_entro(self, sid):
            await self._peer(sid, ofrece=False)     # la persona nueva manda la oferta
            if self._idle: self._idle.cancel(); self._idle = None

        async def _cerrar_peer(self, sid):
            peer = self.peers.pop(sid, None)
            if peer:
                try: await peer["pc"].close()
                except Exception: pass
            if not self.peers and not self.cerrada: self._avisar_idle()

        # --- cola ---
        async def encolar(self, cancion, canal):
            if self._idle: self._idle.cancel(); self._idle = None
            self.canal = canal
            if self.anfitrion is None: self.anfitrion = cancion.get("pidio_id")
            if len(self.cola) >= MAX_COLA: return None
            self.cola.append(cancion)
            if not self.reproduciendo:
                await self._siguiente(avisar=False)
                return 0
            return len(self.cola)

        async def _siguiente(self, avisar=True):
            if self.cerrada: return
            if self.actual: self.historial = (self.historial + [self.actual])[-20:]
            self.actual = None
            while self.cola:
                c = self.cola.pop(0)
                try:
                    if c.get("encoded"):                    # Lavalink: el audio llega por el servidor de voz falso
                        self.actual = c
                        self.pista.pausado = False
                        await self.b.motor.reproducir(self, c, self.guild_id, self.pista.alimentar, self._aviso_voz)
                    else:
                        if time.time() - c["ts"] > 600:     # el enlace directo caduca: se pide de nuevo
                            c = await asyncio.get_running_loop().run_in_executor(None, resolver_cancion, c["web"]) | {"pidio": c.get("pidio")}
                        await self.pista.reproducir(c["url"], c.get("headers"))
                        self.actual = c
                    self._acum, self._t_base = 0.0, time.monotonic()
                    await self._panel_nuevo()
                    self._avisar_idle()
                    return
                except Exception as e:
                    logger.warning(f"[Maxenger] No se pudo reproducir {c.get('titulo')}: {e!r}")
                    if self.canal: await self.canal.send(f"❌ No pude reproducir **{c.get('titulo')}**, paso a la siguiente.")
            await self._quitar_panel()
            if avisar and self.canal: await self.canal.send("⏹️ Se acabó la cola.")
            if self.b.motor is not None:
                try: await self.b.motor.liberar(self.guild_id)
                except Exception: pass
            self._avisar_idle()


        # --- panel del reproductor (como en Discord) ---
        def _pos(self):
            a = self.actual
            if not a: return 0
            if a.get("encoded") and self.b.motor is not None:
                p = self.b.motor.posicion(self.guild_id, self.pista.pausado)
                if p is not None: return max(0, min(p, a.get("duracion") or p))
            p = self._acum + (time.monotonic() - self._t_base if self._t_base is not None else 0)
            return max(0, min(p, a.get("duracion") or p))

        def _color(self):
            try:
                m = self.b.bot.get_cog("Music")
                c = m._cargar_color(None) if m and hasattr(m, "_cargar_color") else None
                if isinstance(c, (tuple, list)) and len(c) == 3: return tuple(int(x) for x in c)
                if isinstance(c, int): return ((c >> 16) & 255, (c >> 8) & 255, c & 255)
            except Exception: pass
            return (184, 134, 11)

        def embed_panel(self):
            a = self.actual
            e = discord.Embed(color=discord.Color.from_rgb(*self._color()))
            if not a: e.title = "⏹️ Nada suena"; return e
            e.set_author(name=f"Reproducido por {a.get('pidio') or '?'}")
            e.title = "⏸️ En pausa:" if self.pista.pausado else "💿 Reproduciendo:"
            titulo = a.get("titulo") or "?"
            e.description = f"[{titulo}]({a['web']})" if str(a.get("web") or "").startswith("http") else f"**{titulo}**"
            if a.get("autor"): e.add_field(name="Artista", value=a["autor"], inline=True)
            dur = a.get("duracion") or 0
            if dur: e.add_field(name="Duración", value=dur_txt(dur), inline=True)
            e.add_field(name="Total en Fila", value=str(len(self.cola)), inline=True)
            if self.cola: e.add_field(name="Siguiente", value=(self.cola[0].get("titulo") or "?")[:100], inline=False)
            if dur:
                pos = self._pos()
                i = min(14, int(pos / dur * 15))
                e.add_field(name="Progreso", value="━" * i + "🔘" + "━" * (14 - i) + f"\n{dur_txt(pos)} / {dur_txt(dur)}", inline=False)
            if a.get("pidio"): e.add_field(name="Pedida por", value=a["pidio"], inline=True)
            if str(a.get("portada") or "").startswith("http"): e.set_thumbnail(url=a["portada"])
            nodo = self.b.motor.nombre_nodo if (a.get("encoded") and self.b.motor is not None) else "yt-dlp"
            e.set_footer(text=f"🎧 Nodo: {nodo}")
            return e

        async def _quitar_panel(self):
            p, self.panel = self.panel, None
            if p is not None:
                try: await p.edit(view=None)
                except Exception: pass

        async def _panel_nuevo(self):
            if not self.canal or not self.actual: return
            if self._tarea_panel: self._tarea_panel.cancel()
            await self._quitar_panel()
            self.panel = await self.canal.send(embed=self.embed_panel(), view=VistaPanel(self))
            if self.panel is not None: self._tarea_panel = asyncio.create_task(self._refrescar())

        async def _refrescar_panel(self):
            if self.panel is not None and self.actual:
                await self.panel.edit(embed=self.embed_panel(), view=VistaPanel(self))

        async def _refrescar(self):
            try:
                while not self.cerrada and self.panel is not None:
                    await asyncio.sleep(1)
                    if self.actual and not self.pista.pausado:
                        try: await self.panel.edit(embed=self.embed_panel())
                        except Exception as e: logger.warning(f"[Maxenger] refrescar panel: {type(e).__name__}: {e!r}")
            except asyncio.CancelledError: pass

        # --- botones ---
        async def _privado(self, it, texto=None, **kw):
            return await it.response.send_message(texto, ephemeral=True, **kw)

        def _puede(self, it, control=True):
            if getattr(it, "voz", None) != self.conv: return "🎧 Entra a la sala de voz donde suena la música para usar esto."
            if control and not self.libre and it._uid != self.anfitrion: return "🔒 Los controles están restringidos: solo quien puso la música puede usarlos."
            return None

        async def clic(self, it, cid):
            if self.cerrada: return await self._privado(it, "La música ya terminó.")
            err = self._puede(it, control=cid in ("prev", "pp", "next"))
            if err: return await self._privado(it, err)
            if cid == "pp":
                await it.response.defer()
                await self.pausar(not self.pista.pausado)
                await self._refrescar_panel()
            elif cid == "next":
                await it.response.defer()
                if not self.actual and not self.cola: return
                await self._siguiente()
                if not self.actual: self.b.sala = None; await self.cerrar()
            elif cid == "prev":
                await it.response.defer()
                await self.anterior()
            elif cid == "fila": await self.fila_ui(it, 0)
            elif cid == "buscar": await it.response.send_modal(ModalBuscar(self))
            elif cid == "perm":
                if it._uid != self.anfitrion: return await self._privado(it, f"🔒 Permisos: **{'todos controlan' if self.libre else 'solo quien puso la música'}**. Solo quien inició la música puede cambiarlos.")
                await self._privado(it, f"🔒 Permisos de los controles (⏮ ⏯ ⏭). Ahora: **{'todos controlan' if self.libre else 'solo tú'}**.", view=VistaPermisos(self))

        async def anterior(self):
            """⏮: si ya van más de 5 s, reinicia la canción; si no, vuelve a la anterior."""
            if self._pos() > 5 or not self.historial:
                if self.actual and self.actual.get("encoded") and self.b.motor is not None: await self.b.motor.mover(self.guild_id, 0)
                elif self.actual: self.cola.insert(0, self.actual); await self._siguiente(avisar=False)
                self._acum, self._t_base = 0.0, time.monotonic()
                await self._refrescar_panel()
            else:
                ant = self.historial.pop()
                if self.actual: self.cola.insert(0, self.actual)
                self.cola.insert(0, ant)
                self.actual = None
                self.historial = self.historial   # no vuelve a guardar la que se interrumpe
                await self._siguiente(avisar=False)

        async def permisos_ui(self, it, libre):
            if it._uid != self.anfitrion: return await self._privado(it, "Solo quien inició la música puede cambiar esto.")
            self.libre = libre
            await it.response.edit_message(content=f"🔒 Permisos guardados: **{'todos controlan' if libre else 'solo tú'}**.", view=VistaPermisos(self))

        async def fila_ui(self, it, pag):
            por = 10
            paginas = max(1, -(-len(self.cola) // por))
            pag = max(0, min(pag, paginas - 1))
            lineas = [f"🎵 Ahora: **{self.actual['titulo']}**"] if self.actual else []
            lineas += [f"`{pag * por + i}.` {c['titulo']}" + (fmt_dur(c.get("duracion")) or "") for i, c in enumerate(self.cola[pag * por:(pag + 1) * por], 1)]
            e = discord.Embed(title="📜 Fila", description="\n".join(lineas) if self.cola or self.actual else "La fila está vacía.", color=discord.Color.from_rgb(*self._color()))
            e.set_footer(text=f"Página {pag + 1}/{paginas} · {len(self.cola)} en fila")
            vista = VistaFila(self, pag, paginas)
            if it._popup: await it.response.edit_message(content="", embed=e, view=vista)
            else: await self._privado(it, None, embed=e, view=vista)

        async def buscar_ui(self, it, consulta):
            if not consulta.strip(): return await self._privado(it, "Escribe qué buscar.")
            await it.response.defer()
            try: lista = await self.b.motor.buscar_lista(consulta, 5) if self.b.motor is not None else []
            except Exception as e: return await self._privado(it, f"❌ No pude buscar: {str(e)[:150]}")
            if not lista: return await self._privado(it, "No encontré nada 😕")
            await self._privado(it, f"🔎 Resultados para **{consulta[:80]}**:", view=VistaResultados(self, lista))

        async def agregar_ui(self, it, cancion):
            if self.cerrada: return await self._privado(it, "La música ya terminó.")
            err = self._puede(it, control=False)
            if err: return await it.response.edit_message(content=err, view=None)
            cancion["pidio"], cancion["pidio_id"] = it.user.display_name, it._uid
            pos = await self.encolar(cancion, self.canal or it.channel)
            if pos is None: return await it.response.edit_message(content=f"La cola está llena (máximo {MAX_COLA}).", view=None)
            await it.response.edit_message(content=f"✅ **{cancion['titulo']}** " + ("suena ahora." if pos == 0 else f"quedó en la fila (#{pos})."), view=None)
            if pos: await self.canal.send(embed=embed_agregada(cancion, pos))
            else: await self._refrescar_panel()

        async def _aviso_voz(self, texto):
            if self.canal: await self.canal.send("⚠️ Lavalink no se pudo conectar al servidor de voz de Maxenger. " + texto)

        async def pausar(self, si):
            if si and self._t_base is not None: self._acum, self._t_base = self._acum + time.monotonic() - self._t_base, None
            elif not si and self._t_base is None and self.actual: self._t_base = time.monotonic()
            self.pista.pausado = si
            if self.actual and self.actual.get("encoded") and self.b.motor is not None:
                await self.b.motor.pausar(self.guild_id, si)

if not VOZ_OK:
    SalaVoz = VistaResultados = None      # sin aiortc no hay música: puente.py ya revisa VOZ_OK antes de usarla
