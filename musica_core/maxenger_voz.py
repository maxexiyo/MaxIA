"""
Lavalink -> Maxenger.  (no es un cog: lo importa cogs/maxenger_bridge.py)

Lavalink solo sabe mandar el audio a un servidor de VOZ DE DISCORD. Aquí se hace pasar por uno:
  1. MaxIA le da a Lavalink un "endpoint" falso (localhost:PUERTO) + token, igual que hace Discord.
  2. Lavalink se conecta a este servidor (WebSocket seguro + UDP) y le manda el audio en Opus cifrado.
  3. Este módulo lo descifra, lo decodifica a PCM y se lo pasa a la sala de voz de Maxenger (WebRTC).

Requisitos: aiohttp, PyNaCl, av (los trae aiortc) y que el Lavalink confíe en el certificado de maxenger_voz.crt.
"""
import asyncio
import datetime
import ipaddress
import json
import logging
import secrets
import ssl
import struct
import time
from pathlib import Path

import aiohttp
from aiohttp import web

logger = logging.getLogger(__name__)

MODO = "aead_xchacha20_poly1305_rtpsize"      # el único que Discord obliga a soportar siempre
HEARTBEAT_MS = 13750
SILENCIO_OPUS = b"\xf8\xff\xfe"


# ---------- Certificado autofirmado (Lavalink conecta por wss://) ----------
def asegurar_certificado(carpeta):
    carpeta = Path(carpeta)
    crt, key = carpeta / "maxenger_voz.crt", carpeta / "maxenger_voz.key"
    if crt.exists() and key.exists():
        return crt, key
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    llave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nombre = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    ahora = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nombre).issuer_name(nombre).public_key(llave.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(ahora - datetime.timedelta(days=1))
            .not_valid_after(ahora + datetime.timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(llave, hashes.SHA256()))
    key.write_bytes(llave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return crt, key


def instrucciones_certificado(crt):
    return (f"Lavalink debe confiar en el certificado `{crt}`. En Ubuntu: "
            f"`sudo cp {crt} /usr/local/share/ca-certificates/ && sudo update-ca-certificates` y reinicia Lavalink. "
            f"Si no basta: `sudo keytool -importcert -noprompt -alias maxenger_voz -file {crt} -cacerts -storepass changeit` (con el mismo Java que usa Lavalink) y reinicia Lavalink.")


# ---------- Servidor de voz falso ----------
class SesionVoz:
    def __init__(self, guild_id, user_id, alimentar):
        self.guild_id, self.user_id = str(guild_id), str(user_id)
        self.session_id = secrets.token_hex(16)
        self.token = secrets.token_hex(16)
        self.ssrc = secrets.randbits(31) or 1
        self.key = None
        self.ws = None
        self.paquetes = 0
        self.alimentar = alimentar          # función(pcm: bytes) que recibe audio s16 estéreo 48 kHz
        self._dec = self._res = None

    def decodificar(self, opus):
        import av
        if self._dec is None:
            self._dec = av.CodecContext.create("opus", "r")
            self._res = av.AudioResampler(format="s16", layout="stereo", rate=48000)
        salida = bytearray()
        for fr in self._dec.decode(av.Packet(opus)):
            r = self._res.resample(fr)
            for f in (r if isinstance(r, list) else [r]):
                if f is not None: salida += f.to_ndarray().tobytes()
        return bytes(salida)


class _UDP(asyncio.DatagramProtocol):
    def __init__(self, srv): self.srv, self.transport = srv, None
    def connection_made(self, transport): self.transport = transport
    def datagram_received(self, data, addr):
        try:
            if len(data) == 74 and data[:2] == b"\x00\x01":          # descubrimiento de IP: "¿cuál es mi dirección?"
                ssrc = struct.unpack(">I", data[4:8])[0]
                resp = struct.pack(">HHI", 2, 70, ssrc) + b"127.0.0.1".ljust(64, b"\x00") + struct.pack(">H", addr[1])
                self.transport.sendto(resp, addr)
            elif len(data) > 16 and data[0] >> 6 == 2:
                self.srv.paquete(data)
        except Exception as e:
            logger.debug(f"[voz-falsa] paquete UDP ignorado: {e!r}")


class ServidorVoz:
    def __init__(self, carpeta, puerto=8443):
        self.carpeta, self.puerto = Path(carpeta), int(puerto)
        self.sesiones = {}       # token -> SesionVoz
        self.por_ssrc = {}
        self.endpoint = f"localhost:{self.puerto}"
        self.crt = None
        self._runner = self._udp = None

    async def iniciar(self):
        self.crt, key = asegurar_certificado(self.carpeta)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(self.crt, key)
        app = web.Application()
        app.router.add_get("/", self._ws)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        await web.TCPSite(self._runner, "127.0.0.1", self.puerto, ssl_context=ctx).start()
        self._udp, _ = await asyncio.get_running_loop().create_datagram_endpoint(lambda: _UDP(self), local_addr=("127.0.0.1", self.puerto))

    async def detener(self):
        if self._udp: self._udp.close()
        if self._runner: await self._runner.cleanup()

    def crear_sesion(self, guild_id, user_id, alimentar):
        s = SesionVoz(guild_id, user_id, alimentar)
        self.sesiones[s.token] = s
        self.por_ssrc[s.ssrc] = s
        return s

    def quitar_sesion(self, s):
        self.sesiones.pop(s.token, None)
        self.por_ssrc.pop(s.ssrc, None)
        if s.ws is not None and not s.ws.closed:
            asyncio.ensure_future(s.ws.close())

    async def _ws(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        logger.info(f"[voz-falsa] Lavalink se conectó (v={request.query.get('v')})")
        await ws.send_json({"op": 8, "d": {"v": int(request.query.get("v", 4)), "heartbeat_interval": HEARTBEAT_MS}})
        ses = None
        async for m in ws:
            if m.type != aiohttp.WSMsgType.TEXT: continue
            try: p = json.loads(m.data)
            except ValueError: continue
            op, d = p.get("op"), p.get("d") or {}
            if op == 0:                                                   # Identify
                ses = self.sesiones.get(d.get("token"))
                if ses is None or str(d.get("server_id") or d.get("guild_id")) != ses.guild_id:
                    await ws.close(code=4004); break
                ses.ws = ws
                await ws.send_json({"op": 2, "d": {"ssrc": ses.ssrc, "ip": "127.0.0.1", "port": self.puerto, "modes": [MODO], "heartbeat_interval": HEARTBEAT_MS}})
            elif op == 3:                                                 # Heartbeat -> ack
                await ws.send_json({"op": 6, "d": ({"t": d.get("t")} if isinstance(d, dict) else d)})
            elif op == 1 and ses is not None:                             # Select Protocol -> clave secreta
                ses.key = secrets.token_bytes(32)
                await ws.send_json({"op": 4, "d": {"mode": MODO, "secret_key": list(ses.key), "audio_codec": "opus", "dave_protocol_version": 0}})
                logger.info("[voz-falsa] Lavalink negoció la conexión; esperando audio")
            elif op == 7:                                                 # Resume
                await ws.send_json({"op": 9, "d": None})
            # op 5 (Speaking), op 15/16/21... se ignoran
        if ses is not None and ses.ws is ws: ses.ws = None
        return ws

    def paquete(self, data):
        ses = self.por_ssrc.get(struct.unpack(">I", data[8:12])[0])
        if ses is None or ses.key is None: return
        from nacl.bindings import crypto_aead_xchacha20poly1305_ietf_decrypt as descifrar
        hlen = 12 + 4 * (data[0] & 0x0F)
        ext = (data[0] >> 4) & 1
        if ext: hlen += 4
        pt = descifrar(data[hlen:-4], data[:hlen], data[-4:] + bytes(20), ses.key)
        if ext: pt = pt[struct.unpack(">H", data[hlen - 2:hlen])[0] * 4:]
        ses.paquetes += 1
        if pt == SILENCIO_OPUS or not pt: return
        pcm = ses.decodificar(pt)
        if pcm: ses.alimentar(pcm)


# ---------- Cliente mínimo del protocolo de Lavalink v4 ----------
class ClienteLavalink:
    def __init__(self, host, port, password, secure, user_id, on_evento):
        self.base = f"{'https' if secure else 'http'}://{host}:{port}"
        self.ws_url = f"{'wss' if secure else 'ws'}://{host}:{port}/v4/websocket"
        self.password, self.user_id, self.on_evento = password, str(user_id), on_evento
        self.session_id = None
        self.posiciones = {}     # guild_id -> (posición en ms, instante en que llegó)
        self._http = None
        self._tarea = None
        self.listo = asyncio.Event()

    @property
    def _h(self): return {"Authorization": self.password}

    async def iniciar(self, espera=10):
        self._http = aiohttp.ClientSession()
        self._tarea = asyncio.create_task(self._bucle())
        await asyncio.wait_for(self.listo.wait(), espera)

    async def detener(self):
        if self._tarea: self._tarea.cancel()
        if self._http: await self._http.close()

    async def _bucle(self):
        espera = 2
        while True:
            try:
                async with self._http.ws_connect(self.ws_url, headers={**self._h, "User-Id": self.user_id, "Client-Name": "MaxIA-Maxenger/1.0"}, heartbeat=30) as ws:
                    espera = 2
                    async for m in ws:
                        if m.type != aiohttp.WSMsgType.TEXT: continue
                        d = json.loads(m.data)
                        if d.get("op") == "ready":
                            self.session_id = d["sessionId"]
                            self.listo.set()
                        elif d.get("op") == "playerUpdate":
                            st = d.get("state") or {}
                            if "position" in st: self.posiciones[str(d.get("guildId"))] = (st["position"], time.monotonic())
                        elif d.get("op") == "event":
                            try: await self.on_evento(d)
                            except Exception as e: logger.warning(f"[lavalink] evento falló: {e!r}")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning(f"[lavalink] websocket caído ({type(e).__name__}: {e}); reintento en {espera}s")
            self.listo.clear(); self.session_id = None
            await asyncio.sleep(espera)
            espera = min(espera * 2, 60)

    async def _req(self, metodo, ruta, **kw):
        async with self._http.request(metodo, self.base + ruta, headers=self._h, timeout=aiohttp.ClientTimeout(total=20), **kw) as r:
            if r.status == 204: return None
            data = await r.json(content_type=None)
            if r.status >= 400: raise RuntimeError(f"Lavalink {r.status}: {(data or {}).get('message')}")
            return data

    async def buscar(self, identificador):
        """Devuelve la lista de pistas encontradas [{'encoded', 'info': {title, length, uri, author...}}]."""
        r = await self._req("GET", "/v4/loadtracks", params={"identifier": identificador})
        t, d = r.get("loadType"), r.get("data")
        if t == "track": return [d]
        if t == "search": return d or []
        if t == "playlist": return d.get("tracks") or []
        if t == "error": raise RuntimeError((d or {}).get("message") or "error de Lavalink")
        return []

    async def reproducir(self, guild_id, encoded, voz=None, pausado=False):
        cuerpo = {"track": {"encoded": encoded}, "paused": pausado}
        if voz: cuerpo["voice"] = voz
        await self._req("PATCH", f"/v4/sessions/{self.session_id}/players/{guild_id}", params={"noReplace": "false"}, json=cuerpo)

    async def pausar(self, guild_id, pausado):
        await self._req("PATCH", f"/v4/sessions/{self.session_id}/players/{guild_id}", json={"paused": bool(pausado)})

    async def mover(self, guild_id, ms):
        self.posiciones[str(guild_id)] = (int(ms), time.monotonic())
        await self._req("PATCH", f"/v4/sessions/{self.session_id}/players/{guild_id}", json={"position": int(ms)})

    async def destruir(self, guild_id):
        try: await self._req("DELETE", f"/v4/sessions/{self.session_id}/players/{guild_id}")
        except Exception: pass


# ---------- Todo junto: lo que usa el puente ----------
class MotorLavalink:
    def __init__(self, carpeta, user_id, nodo, puerto_voz=8443):
        self.voz = ServidorVoz(carpeta, puerto_voz)
        self.lava = ClienteLavalink(nodo["host"], nodo["port"], nodo["password"], nodo.get("secure", False), user_id, self._evento)
        self.user_id = user_id
        self.salas = {}          # guild_id (str) -> (sala, sesion de voz)
        self.errores = {}        # guild_id (str) -> último motivo de fallo que dijo Lavalink

    async def iniciar(self):
        await self.voz.iniciar()
        await self.lava.iniciar()

    async def detener(self):
        await self.lava.detener()
        await self.voz.detener()

    async def buscar(self, consulta):
        import re
        q = consulta.strip()
        if not re.match(r"https?://", q) and not re.match(r"^[a-z]{2,4}search:", q, re.I): q = f"ytmsearch:{q}"
        es_busqueda = q.startswith("ytmsearch:")
        texto = q.split(":", 1)[1] if es_busqueda else None
        pedidos = [self.lava.buscar(q)] + ([self.lava.buscar("ytsearch:" + texto), self.lava.buscar("scsearch:" + texto)] if es_busqueda else [])
        res = await asyncio.gather(*pedidos, return_exceptions=True)
        listas = [r for r in res if isinstance(r, list) and r]
        if not listas:
            err = next((r for r in res if isinstance(r, Exception)), None)
            raise RuntimeError(str(err) if err else "sin resultados")
        # la primera es la que suena; el resto (otras versiones / otras fuentes) son respaldo si Lavalink no la puede cargar
        vistos, cands = set(), []
        for lista in listas:
            for p in lista[:3]:
                if p["encoded"] not in vistos:
                    vistos.add(p["encoded"]); cands.append(self._cancion(p))
        c = cands[0]
        c["alt"] = cands[1:6]
        return c

    @staticmethod
    def _cancion(p):
        i = p["info"]
        return {"titulo": i.get("title") or "Sin título", "encoded": p["encoded"], "web": i.get("uri"), "autor": i.get("author"),
                "portada": i.get("artworkUrl"), "duracion": (i.get("length") or 0) // 1000, "ts": time.time()}

    async def reproducir(self, sala, cancion, guild_id, alimentar, al_fallar=None):
        gid = str(guild_id)
        if gid not in self.salas or self.salas[gid][0] is not sala:
            self.salas[gid] = (sala, self.voz.crear_sesion(gid, self.user_id, alimentar))
        sesion = self.salas[gid][1]
        voz = None
        if not getattr(sesion, "enviada", False):
            voz = {"token": sesion.token, "endpoint": self.voz.endpoint, "sessionId": sesion.session_id, "channelId": str(sala.conv)}
            sesion.enviada = True
        await self.lava.reproducir(gid, cancion["encoded"], voz)
        self.lava.posiciones[gid] = (0, time.monotonic())
        if voz and al_fallar: asyncio.create_task(self._vigilar(sesion, al_fallar))

    async def _vigilar(self, sesion, al_fallar):
        for _ in range(16):
            await asyncio.sleep(0.5)
            if sesion.ws is not None: return
        await al_fallar(instrucciones_certificado(self.voz.crt))

    async def pausar(self, guild_id, pausado):
        await self.lava.pausar(guild_id, pausado)

    async def mover(self, guild_id, ms):
        await self.lava.mover(guild_id, ms)

    def posicion(self, guild_id, pausado=False):
        """Segundos reproducidos de la canción actual (según los playerUpdate de Lavalink), o None."""
        p = self.lava.posiciones.get(str(guild_id))
        if not p: return None
        return (p[0] + (0 if pausado else (time.monotonic() - p[1]) * 1000)) / 1000

    @property
    def nombre_nodo(self):
        h = self.lava.base.split("//", 1)[-1].split(":")[0]
        return "Local" if h in ("127.0.0.1", "localhost") else h

    async def buscar_lista(self, consulta, n=5):
        """Hasta n resultados distintos (para el selector del botón Buscar)."""
        import re
        q = consulta.strip()
        if not re.match(r"https?://", q) and not re.match(r"^[a-z]{2,4}search:", q, re.I): q = f"ytmsearch:{q}"
        pistas = await self.lava.buscar(q)
        if not pistas and q.startswith("ytmsearch:"): pistas = await self.lava.buscar("ytsearch:" + q.split(":", 1)[1])
        return [self._cancion(p) for p in pistas[:n]]

    async def liberar(self, guild_id):
        """Termina la canción/player pero deja lista la sesión de voz (la próxima canción manda la voz otra vez)."""
        await self.lava.destruir(str(guild_id))
        par = self.salas.get(str(guild_id))
        if par: par[1].enviada = False

    async def detener_sala(self, guild_id):
        gid = str(guild_id)
        await self.lava.destruir(gid)
        par = self.salas.pop(gid, None)
        self.lava.posiciones.pop(gid, None)
        if par: self.voz.quitar_sesion(par[1])

    async def _evento(self, d):
        gid = str(d.get("guildId"))
        par = self.salas.get(gid)
        if not par: return
        sala = par[0]
        tipo = d.get("type")
        if tipo == "TrackExceptionEvent":
            ex = d.get("exception") or {}
            self.errores[gid] = f"{ex.get('message') or '?'} ({ex.get('cause') or ex.get('severity') or ''})".strip()
            logger.warning(f"[lavalink] No cargó la canción: {self.errores[gid]}")
        elif tipo == "TrackEndEvent" and d.get("reason") == "loadFailed":
            causa = self.errores.pop(gid, None)
            actual = sala.actual
            if actual and actual.get("alt"):                       # se prueba con otra versión/otra fuente
                nueva = dict(actual["alt"][0], alt=actual["alt"][1:], pidio=actual.get("pidio"))
                sala.actual = nueva
                if sala.canal: await sala.canal.send(f"⚠️ Lavalink no pudo cargar esa versión, pruebo otra: **{nueva['titulo']}**")
                try: await self.reproducir(sala, nueva, sala.guild_id, sala.pista.alimentar)
                except Exception as e: logger.warning(f"[lavalink] reintento falló: {e!r}")
                return
            if sala.canal: await sala.canal.send("❌ Lavalink no pudo cargar esa canción" + (f": `{causa[:150]}`" if causa else "") + ". Paso a la siguiente.")
            asyncio.create_task(sala._siguiente())
        elif tipo == "TrackEndEvent" and d.get("reason") == "finished":
            asyncio.create_task(sala._siguiente())