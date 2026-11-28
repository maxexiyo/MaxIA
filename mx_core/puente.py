"""El cog que conecta MaxIA con Maxenger (Socket.IO /bots)."""
from .comun import *
from .enlace import MaxengerLink
from .voz import SalaVoz, VistaResultados, VOZ_OK, LAVA_OK, YTDLP_OK
from .voz_discord import MxVoiceClient
from .ayuda import ayuda_general, ayuda_comando
from .acciones_ia import accion_ia, agregar_canciones
from .vinculos import AYUDA_ID_DISCORD, LINKS, RE_DISCORD_ID, RE_MX_ID, SILENCIOS_FILE, textos_vinculo
from .voz import MAX_COLA, MUSICA, buscar_cancion, embed_agregada, embed_cancion
from .fiesta import MxGuild
from .mensajes import MxChannel
from .mensajes import MxCtx, MxMessage
from .componentes import MxInteraction, MxSent
from .permisos import MxUser
from .argumentos import _tipo, parsear_args, uso_comando

class MaxengerBridge(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.url = (os.getenv("MAXENGER_URL") or "").strip().rstrip("/")
        self.token = (os.getenv("MAXENGER_TOKEN") or "").strip()
        self.sio = None
        self.bot_user_id = 0
        self._task = None
        self._tareas = set()
        self._vistos = OrderedDict()
        self.motor = None                # MotorLavalink (servidor de voz falso + cliente de Lavalink), se crea al primer play
        self._motor_lock = asyncio.Lock()
        self.vc = None                   # MxVoiceClient (cliente de voz que ven los cogs de Discord)
        self.sala = None                 # SalaVoz actual (el bot solo puede estar en una sala de voz a la vez)
        self._nombres = OrderedDict()    # id Maxenger -> nombre (para resolver @menciones en los argumentos)
        self.vistas = OrderedDict()      # ("m", id_mensaje) | ("p", id_usuario, id_ventana) -> discord.ui.View con botones vivos
        self.modales = {}                # "usuario:custom_id" -> (modal, interacción)

    # ---------- "Timeout" simulado (Maxenger no lo tiene): se borra lo que escriba la persona hasta que se acabe ----------
    def _silencios(self):
        if not hasattr(self, "_sil"):
            try: self._sil = {k: float(v) for k, v in json.loads(SILENCIOS_FILE.read_text(encoding="utf-8")).items()}
            except Exception: self._sil = {}
        return self._sil
    def silenciado(self, party, user):
        s, k = self._silencios(), f"{party}:{user}"
        t = s.get(k, 0)
        if t and t <= time.time():
            s.pop(k, None); self._guardar_silencios(); return 0
        return t
    def silenciar(self, party, user, segundos):
        s = self._silencios()
        if segundos: s[f"{party}:{user}"] = time.time() + float(segundos)
        else: s.pop(f"{party}:{user}", None)
        self._guardar_silencios()
    def _guardar_silencios(self):
        try: SILENCIOS_FILE.write_text(json.dumps(self._silencios()), encoding="utf-8")
        except Exception as e: logger.warning(f"[Maxenger] no se pudo guardar los silencios: {e}")

    def tarea(self, coro):
        t = asyncio.create_task(coro)
        self._tareas.add(t)
        t.add_done_callback(self._tareas.discard)
        return t

    def _usuario(self, texto):
        """Convierte '@alguien' / <@id> / id de Maxenger / id de Discord en un usuario para comandos que piden Member/User."""
        t = texto.strip()
        m = RE_MENCION.match(t)
        if m: mx = int(m.group(1))
        elif RE_MX_ID.match(t): mx = int(t)
        elif RE_DISCORD_ID.match(t): return MxUser(0, f"usuario{t}", int(t))
        else:
            nombre = t.lstrip("@").lower()
            mx = next((k for k, v in self._nombres.items() if (v or "").lower() == nombre), None)
            if mx is None: raise ValueError(texto)
        return MxUser(mx, self._nombres.get(mx), LINKS.discord_for(mx))

    # ---------- Conexión ----------
    async def cog_load(self):
        if not self.url or not self.token:
            logger.warning("🔌 Maxenger desactivado: faltan MAXENGER_URL y/o MAXENGER_TOKEN en el .env")
            return
        self._task = asyncio.create_task(self._conectar_siempre())

    async def cog_unload(self):
        if self._task: self._task.cancel()
        await self._cerrar_sala()
        if self.motor is not None:
            try: await self.motor.detener()
            except Exception: pass
        if self.sio:
            try: await self.sio.disconnect()
            except Exception: pass

    async def _conectar_siempre(self):
        self.sio = sio = socketio.AsyncClient(reconnection=True, reconnection_attempts=0, reconnection_delay=2,
                                              reconnection_delay_max=60, logger=False, engineio_logger=False)
        sio.on("connect", self._on_connect, namespace=NS)
        sio.on("disconnect", self._on_disconnect, namespace=NS)
        sio.on("ready", self._on_ready, namespace=NS)
        sio.on("message:new", self._on_message, namespace=NS)
        sio.on("interaction", self._on_interaction, namespace=NS)
        sio.on("call:peer-joined", self._on_peer_joined, namespace=NS)
        sio.on("call:peer-left", self._on_peer_left, namespace=NS)
        sio.on("call:signal", self._on_signal, namespace=NS)
        sio.on("call:ended", self._on_call_ended, namespace=NS)
        espera = 5
        while True:
            try:
                await sio.connect(self.url, namespaces=[NS], auth={"token": self.token}, transports=["websocket"])
                espera = 5
                await sio.wait()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning(f"🔌 Maxenger: no se pudo conectar ({type(e).__name__}: {e}). ¿URL/token correctos? Reintento en {espera}s")
                try: await sio.disconnect()
                except Exception: pass
                await asyncio.sleep(espera)
                espera = min(espera * 2, 120)

    async def _on_connect(self, *a):
        print("🔌 Maxenger: conectado")

    async def _on_disconnect(self, *a):
        logger.warning("🔌 Maxenger: desconectado (reintentando solo)")
        await self._cerrar_sala(salir=False)

    # ---------- Botones, menús y formularios ----------
    def registrar_vista(self, view, msg, popup=None, uid=None):
        clave = ("p", int(uid), popup) if popup else ("m", int(msg._mx_id))
        self.vistas[clave] = view
        self.vistas.move_to_end(clave)
        while len(self.vistas) > 300: self.vistas.popitem(last=False)

    async def _on_interaction(self, d):
        try:
            if not d: return
            u = d.get("user") or {}
            guild = MxGuild(d.get("party_id"), d.get("party_name"), self.bot_user_id)
            canal = MxChannel(self, guild, d["conversation_id"], d.get("channel_name"))
            user = MxUser(u.get("id"), u.get("name"), LINKS.discord_for(u.get("id")))
            self._nombres[user._mx_id] = user.display_name
            cid, popup = d.get("custom_id"), d.get("popup_id")
            mensaje = MxSent(self, int(d["conversation_id"]), int(d["message_id"]), "", guild.me) if d.get("message_id") else None
            it = MxInteraction(self, d, canal, user, mensaje)
            it.voz = d.get("voice_conversation_id")
            if d.get("kind") == "modal":
                par = self.modales.pop(f"{user._mx_id}:{cid}", None)
                if not par: return
                modal = par[0]
                vals = d.get("values") or {}
                for item in modal.children:
                    if isinstance(item, discord.ui.TextInput): item._value = str(vals.get(item.custom_id, ""))
                it.type = discord.InteractionType.modal_submit
                await modal.on_submit(it)
                return
            view = self.vistas.get(("p", user._mx_id, popup)) if popup else self.vistas.get(("m", int(d.get("message_id") or 0)))
            item = next((i for i in getattr(view, "children", []) if getattr(i, "custom_id", None) == cid), None)
            if item is None:
                return await self.mx_call("interaction:reply", {"user_id": user._mx_id, "conversation_id": canal._conv, "text": "⌛ Este botón ya expiró."})
            if isinstance(item, discord.ui.Select): item._values = [str(v) for v in (d.get("values") or [])]
            if not await view.interaction_check(it): return
            await item.callback(it)
        except Exception as e:
            logger.error(f"❌ [Maxenger] Error en un botón: {type(e).__name__}: {e!r}")
            try: await self.mx_call("interaction:reply", {"user_id": (d.get("user") or {}).get("id"), "conversation_id": d.get("conversation_id"), "text": "❌ Algo falló con ese botón."})
            except Exception: pass

    # ---------- Voz: eventos de la llamada ----------
    async def _cerrar_sala(self, salir=True):
        sala, self.sala = self.sala, None
        self.vc = None
        if sala:
            try: await sala.cerrar(salir=salir)
            except Exception as e: logger.warning(f"[Maxenger] Error cerrando la sala de voz: {e!r}")

    async def _on_peer_joined(self, m):
        if self.sala and m.get("conversation_id") == self.sala.conv: await self.sala.peer_entro(m.get("socket_id"))

    async def _on_peer_left(self, m):
        if self.sala and m.get("conversation_id") == self.sala.conv: await self.sala._cerrar_peer(m.get("socket_id"))

    async def _on_signal(self, m):
        if not self.sala or not m: return
        try: await self.sala.senal(m.get("from"), m.get("data") or {})
        except Exception as e: logger.warning(f"[Maxenger] Señal de llamada falló: {type(e).__name__}: {e!r}")

    async def _on_call_ended(self, m):
        if self.sala and (m or {}).get("conversation_id") == self.sala.conv: await self._cerrar_sala(salir=False)

    async def senal(self, sid, payload):
        if self.sio and self.sio.connected:
            await self.sio.emit("call:signal", {"to": sid, "data": payload}, namespace=NS)

    async def _entrar_voz(self, conv):
        if self.sala and self.sala.conv == int(conv) and not self.sala.cerrada: return self.sala
        await self._cerrar_sala()
        sala = SalaVoz(self, conv)
        self.sala = sala
        try: await sala.unirse()
        except Exception:
            self.sala = None
            await sala.cerrar(salir=False)
            raise
        return sala

    async def _asegurar_motor(self):
        """Arranca (una vez) el servidor de voz falso y la conexión al Lavalink propio. None si no se puede."""
        if self.motor is not None or not LAVA_OK: return self.motor
        async with self._motor_lock:
            if self.motor is not None: return self.motor
            try:
                from musica_core.maxenger_voz import MotorLavalink
                from musica_core.nodos import LAVALINK_NODES_CONFIG
                env = (os.getenv("MAXENGER_LAVALINK") or "").split(",")      # opcional: host,puerto,password,secure
                if len(env) >= 3 and env[0]:
                    nodo = {"host": env[0], "port": int(env[1]), "password": env[2], "secure": len(env) > 3 and env[3].lower() in ("1", "true", "si")}
                else:
                    nodo = next((n for n in LAVALINK_NODES_CONFIG if n["host"] in ("127.0.0.1", "localhost")), None)
                if nodo is None: raise RuntimeError("no hay un Lavalink local en LAVALINK_NODES_CONFIG (ni MAXENGER_LAVALINK en el .env)")
                m = MotorLavalink(Path(__file__).resolve().parent.parent, MX_OFFSET + int(self.bot_user_id or 1), nodo, int(os.getenv("MAXENGER_VOZ_PUERTO") or 8443))
                await m.iniciar()
                self.motor = m
                print(f"🎵 Maxenger: música por Lavalink lista ({nodo['host']}:{nodo['port']}, voz falsa en localhost:{m.voz.puerto}).\n   {__import__('musica_core.maxenger_voz', fromlist=['x']).instrucciones_certificado(m.voz.crt)}")
            except Exception as e:
                print(f"⚠️ Maxenger: música por Lavalink no disponible ({type(e).__name__}: {e})" + ("; uso yt-dlp" if YTDLP_OK else ""))
        return self.motor

    async def _musica(self, msg, accion, args):
        enviar = lambda t: msg.channel.send(t, reply_to=msg)
        if not VOZ_OK:
            return await enviar("🎧 La música en Maxenger necesita `aiortc` y no se pudo cargar. Revisa la consola al iniciar MaxIA.")
        sala = self.sala
        if accion == "helpm":
            e = discord.Embed(title="🎶 Ayuda de Música - Comandos & Permisos", description="Lista de comandos disponibles para el sistema de música de Max:", color=discord.Color.gold())
            e.add_field(name="📜 Comandos", value=(
                "`!max play <canción/url>` - reproduce música en tu sala de voz.\n"
                "`!max buscarm <búsqueda>` - busca una canción con resultados para elegir.\n"
                "`!max mfila` - muestra la cola de reproducción.\n"
                "`!max next` / `!max skip` - pasa a la siguiente canción.\n"
                "`!max previous` - regresa a la canción anterior.\n"
                "`!max pause` / `!max reanude` - pausa o reanuda.\n"
                "`!max stop` - sale de la sala y limpia la cola."), inline=False)
            e.add_field(name="🔒 Permisos", value=("🌐 Libres (todos en la sala)" if (sala is None or sala.libre) else "🔒 Restringidos (solo quien puso la música)"), inline=False)
            return await msg.channel.send(embed=e, reply_to=msg)
        if accion == "search":
            if not args.strip(): return await enviar("Dime qué buscar: `!max buscarm <canción>`")
            if not msg.voz: return await enviar("🎧 Primero entra a una sala de voz de esta fiesta.")
            async with msg.channel.typing():
                if await self._asegurar_motor() is None: return await enviar("🎧 La búsqueda necesita el Lavalink local, que no está disponible.")
                try:
                    lista = await self.motor.buscar_lista(args, 5)
                    sala = await self._entrar_voz(msg.voz)
                except Exception as e: return await enviar(f"❌ No pude buscar: {str(e)[:150]}")
            if not lista: return await enviar("No encontré nada 😕")
            return await msg.channel.send(f"🔎 Resultados para **{args[:80]}**:", view=VistaResultados(sala, lista), reply_to=msg)
        if accion == "play":
            if not args.strip(): return await enviar("Dime qué reproducir: `!max play <canción o enlace>`")
            print(f"[Maxenger] play: sala de voz de {msg.author.display_name} = {msg.voz}")
            if not msg.voz:
                return await enviar("🎧 Primero entra a una sala de voz de esta fiesta y luego pídeme la canción. "
                                    "_(Si ya estás en una, el servidor de Maxenger no mandó tu sala: faltan los archivos nuevos de backend/ o reiniciarlo.)_")
            async with msg.channel.typing():
                cancion = None
                if await self._asegurar_motor() is not None:
                    try: cancion = await self.motor.buscar(args)
                    except Exception as e:
                        if not YTDLP_OK: return await enviar(f"❌ No pude encontrar eso: {str(e)[:150]}")
                if cancion is None:
                    if not YTDLP_OK: return await enviar("🎧 No hay con qué reproducir: Lavalink local no disponible y yt-dlp/ffmpeg tampoco. Revisa la consola.")
                    try: cancion = await buscar_cancion(args)
                    except Exception as e: return await enviar(f"❌ No pude encontrar eso: {str(e)[:150]}")
                try: sala = await self._entrar_voz(msg.voz)
                except Exception as e: return await enviar(f"❌ No pude entrar a la sala de voz: {e}")
            cancion["pidio"], cancion["pidio_id"] = msg.author.display_name, msg.author._mx_id
            pos = await sala.encolar(cancion, msg.channel)
            if pos is None: return await enviar(f"La cola está llena (máximo {MAX_COLA}).")
            if pos: return await msg.channel.send(embed=embed_agregada(cancion, pos), reply_to=msg)    # si suena ya, el panel lo manda _siguiente
        if sala is None or sala.cerrada:
            return await enviar("No estoy reproduciendo nada ahora mismo. Usa `!max play <canción>` estando en una sala de voz.")
        if accion == "skip":
            if not sala.actual and not sala.cola: return await enviar("No hay nada que saltar.")
            await sala._siguiente()
            if not sala.actual: await enviar("⏭️ Saltada.")
        elif accion == "stop":
            self.sala = None
            await sala.cerrar()
            await enviar("⏹️ Listo, me salí de la sala de voz.")
        elif accion == "prev":
            await sala.anterior()
        elif accion == "pause":
            await sala.pausar(True)
            await sala._refrescar_panel()
        elif accion == "resume":
            await sala.pausar(False)
            await sala._refrescar_panel()
        elif accion == "np":
            a = sala.actual
            await (msg.channel.send(embed=embed_cancion("🎵 Suena ahora", a), reply_to=msg) if a else enviar("No suena nada."))
        elif accion == "queue":
            lineas = ([f"🎵 Ahora: **{sala.actual['titulo']}**"] if sala.actual else []) + [f"{i}. {c['titulo']}" for i, c in enumerate(sala.cola[:15], 1)]
            if len(sala.cola) > 15: lineas.append(f"... y {len(sala.cola) - 15} más")
            await (msg.channel.send(embed=discord.Embed(title="📜 Cola", description="\n".join(lineas), color=0x8B5CFF), reply_to=msg) if lineas else enviar("La cola está vacía."))

    async def _on_ready(self, data):
        self.bot_user_id = int((data or {}).get("user_id") or 0)
        print(f"✅ Maxenger: MaxIA listo (prefijo !{(data or {}).get('prefix')})")
        t = asyncio.create_task(self._registrar_comandos())      # publica sus comandos para el autocompletado "/" del chat
        self._tareas.add(t)
        t.add_done_callback(self._tareas.discard)

    # ---------- Acciones hacia Maxenger ----------
    async def mx_call(self, evento, datos, timeout=15):
        if not self.sio or not self.sio.connected:
            return {"ok": False, "error": "sin conexión con Maxenger"}
        try:
            return await self.sio.call(evento, datos, namespace=NS, timeout=timeout) or {"ok": False, "error": "sin respuesta"}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    async def mx_dm(self, user_id, texto, embeds):
        """Mensaje directo del bot (dm:send). Solo funciona con quien comparte fiesta con el bot."""
        dicts = [d for d in (embed_a_dict(e) for e in embeds) if d][:5]
        cuerpo = RE_EMOJI_DC.sub(r":\1:", str(texto)).strip() if texto else ""
        if not cuerpo and not dicts: return {"ok": True}
        return await self.mx_call("dm:send", {"user_id": int(user_id), "body": cuerpo[:3500], "embeds": dicts})

    async def conectar_voz(self, guild, conv):
        """Entra a una sala de voz (como VoiceChannel.connect) y devuelve el cliente de voz que usan los cogs."""
        if not VOZ_OK: raise RuntimeError("la voz en Maxenger necesita aiortc y no se pudo cargar")
        sala = await self._entrar_voz(conv)
        if self.vc is None or self.vc.sala is not sala: self.vc = MxVoiceClient(self, guild, sala)
        return self.vc

    def voice_client_para(self, guild):
        """El cliente de voz del bot si está en una sala de esa fiesta (guild.voice_client / ctx.voice_client)."""
        vc = self.vc
        return vc if vc is not None and vc.is_connected() and vc.guild._mx_id == guild._mx_id else None

    def voice_client_por_id(self, guild_id):
        vc = self.vc
        return vc if vc is not None and vc.is_connected() and vc.guild.id == guild_id else None

    async def mx_typing(self, conv, activo):
        try:
            if self.sio and self.sio.connected:
                await self.sio.emit("typing", {"conversation_id": conv, "typing": bool(activo)}, namespace=NS)
        except Exception:
            pass

    async def mx_reaccionar(self, conv, msg_id, emoji):
        e = str(emoji)
        if e.startswith("<"):    # emoji personalizado de Discord: no existe en Maxenger
            logger.info(f"[Maxenger] Reacción omitida (emoji de Discord): {e}")
            return
        ack = await self.mx_call("reaction:set", {"conversation_id": conv, "message_id": msg_id, "emoji": e, "on": True})
        if not ack.get("ok"):
            logger.warning(f"[Maxenger] No se pudo reaccionar con {e}: {ack.get('error')}")

    # ---------- Enlace con la IA ----------
    def _ai(self):
        ai = self.bot.get_cog("AIModule")
        if ai and not getattr(ai, "_mx_parcheado", False):
            self._parchear(ai)
        return ai

    def _parchear(self, ai):
        """enviar_personaje manda por webhook de Discord. Para canales de Maxenger se manda directo (y con cita);
        para Discord se llama al original sin cambios."""
        original = ai.enviar_personaje

        async def enviar_personaje(canal, texto, clave=None, *a, responder_a=None, guardar=True, guild_id=None, **kw):
            if not isinstance(canal, MxChannel):
                return await original(canal, texto, clave, *a, responder_a=responder_a, guardar=guardar, guild_id=guild_id, **kw)
            enviado = await canal.send(texto, reply_to=responder_a)
            if enviado is not None:
                ai.ai_generated_messages.add(enviado.id)
                if guardar:
                    ai.save_guild_message(guild_id or canal.guild.id, canal.id, "MaxIA", "model", texto, is_ai=True)
            return enviado

        ai.enviar_personaje = enviar_personaje

        original_accion = ai.ejecutar_accion_bot

        async def ejecutar_accion_bot(tool_name, tool_input, origen):
            if not getattr(origen, "_mx", False):
                return await original_accion(tool_name, tool_input, origen)
            try:
                return await accion_ia(self, tool_name, tool_input or {}, origen, ai)
            except Exception as e:
                print(f"⚠️ [Maxenger] Acción '{tool_name}' falló: {type(e).__name__}: {e}")
                return f"No se pudo completar la acción ({type(e).__name__}). Dile que algo falló."

        ai.ejecutar_accion_bot = ejecutar_accion_bot
        ai._mx_parcheado = True

    # ---------- Comandos (autocompletado en el chat de Maxenger) ----------
    def _compatible(self, cmd):
        """Un comando de Discord (cualquier cog) funciona en Maxenger si todos sus argumentos se pueden armar desde texto.
        Los permisos (@has_permissions, is_owner, etc.) se comprueban al ejecutarlo, no aquí."""
        if BLOQUEADOS & {cmd.name.lower(), *(a.lower() for a in cmd.aliases), cmd.qualified_name.split()[0].lower()}: return False
        if isinstance(cmd.cog, (MaxengerBridge, MaxengerLink)): return False
        if self._usa_voz(cmd): return False      # comandos que usan voz de Discord y no están adaptados
        return all(_tipo(p.annotation) is not None for p in cmd.clean_params.values())

    _voz_cache = {}

    def _usa_voz(self, cmd):
        """Detecta solo los comandos que dependen de un canal de voz de Discord (miran el código del comando)."""
        k = cmd.qualified_name
        if k not in self._voz_cache:
            try: src = inspect.getsource(cmd.callback)
            except Exception: src = ""
            src = src.replace("is_voice_message", "")          # los audios de voz (notas) sí se pueden leer
            usa = bool(re.search(r"voice|canal de voz|VoiceClient", src, re.IGNORECASE))
            # leervc / dejardeleer (lector TTS) están adaptados a las salas de voz de Maxenger (voz_discord.py)
            self._voz_cache[k] = usa and not (VOZ_OK and k in ("leervc", "dejardeleer"))
        return self._voz_cache[k]

    def _resolver(self, raw):
        """'grupo sub args' -> (comando, 'args'). Soporta alias y subcomandos (commands.Group)."""
        palabras = raw.split(None, 6)
        cmd = self.bot.get_command(palabras[0].lower()) if palabras else None
        if cmd is None: return None, raw
        usadas = 1
        while isinstance(cmd, commands.Group) and usadas < len(palabras):
            sub = cmd.get_command(palabras[usadas].lower())
            if sub is None: break
            cmd, usadas = sub, usadas + 1
        partes = raw.split(None, usadas)
        return cmd, (partes[usadas] if len(partes) > usadas else "")

    async def _registrar_comandos(self):
        ai = None
        for _ in range(30):                              # espera a que el cog de la IA esté cargado
            ai = self.bot.get_cog("AIModule")
            if ai: break
            await asyncio.sleep(1)
        if not ai:
            print("⚠️ Maxenger: no se encontró el cog 'AIModule', así que no se publicaron comandos para el autocompletado")
            return
        libres, con_permisos, omitidos = [], [], []
        for cmd in self.bot.commands:                    # comandos de TODOS los cogs (los subcomandos se escriben después del grupo)
            if cmd.name in PROPIOS: continue
            if cmd.hidden or not cmd.enabled or not self._compatible(cmd) or not RE_NOMBRE_CMD.match(cmd.name):
                omitidos.append(cmd.name)
                continue
            desc = (cmd.brief or cmd.short_doc or cmd.description or "").strip().split("\n")[0][:100]
            args = [{"name": p.name, "required": p.default is p.empty} for p in cmd.clean_params.values()][:5]
            (con_permisos if cmd.checks else libres).append({"name": cmd.name, "description": desc, "args": args})
        extra = [
            {"name": "play", "description": "Reproduce música en tu sala de voz", "args": [{"name": "cancion", "required": True}]},
            {"name": "skip", "description": "Salta a la siguiente canción", "args": []},
            {"name": "stop", "description": "Detiene la música y me saco de la sala de voz", "args": []},
            {"name": "pause", "description": "Pausa la música", "args": []},
            {"name": "resume", "description": "Continúa la música", "args": []},
            {"name": "queue", "description": "Muestra la cola de canciones", "args": []},
            {"name": "vincular", "description": "Sincroniza tu memoria con tu cuenta de Discord", "args": [{"name": "id_discord", "required": False}]},
            {"name": "desvincular", "description": "Quita la sincronización de memoria con Discord", "args": []},
        ]
        lista = (extra + libres + con_permisos)[:50]    # Maxenger acepta máximo 50: primero los de todos, luego los de permisos
        ack = await self.mx_call("commands:register", {"commands": lista})
        if ack.get("ok"):
            print(f"🧩 Maxenger: {ack.get('count')} comandos publicados para el autocompletado: {', '.join(c['name'] for c in lista) or '(ninguno)'}"
                  + (f"  | solo en Discord: {', '.join(omitidos)}" if omitidos else ""))
        else:
            print(f"⚠️ Maxenger: no se pudieron publicar los comandos: {ack.get('error')}  (¿reiniciaste el servidor de Maxenger con los archivos nuevos?)")

    # ---------- Mensajes entrantes ----------
    async def _on_message(self, data):
        try:
            mid = data["message"]["id"]
        except Exception:
            return
        if mid in self._vistos:
            return
        self._vistos[mid] = 1
        while len(self._vistos) > 500: self._vistos.popitem(last=False)
        t = asyncio.create_task(self._procesar(data))
        self._tareas.add(t)
        t.add_done_callback(self._tareas.discard)

    async def _procesar(self, data):
        try:
            ai = self._ai()
            if not ai:
                return
            m = data["message"]
            if int(m.get("sender_id") or 0) == self.bot_user_id:
                return
            msg = MxMessage(self, data)
            if self.silenciado(msg.guild._mx_id, msg.author._mx_id):
                return await msg.delete()
            self._nombres[msg.author._mx_id] = msg.author.display_name
            while len(self._nombres) > 2000: self._nombres.popitem(last=False)
            gid, cid = msg.guild.id, msg.channel.id
            content = ai.limpiar_emojis_texto(msg.content.strip())

            # Igual que on_message en Discord: toda plática queda en la memoria del canal (si no es ignorado)
            if not msg.author.linked:      # vinculado: se conservan los nombres que Maxia ya tiene de su cuenta de Discord
                ai.save_user_names(msg.author.id, msg.author.display_name, gid, msg.author.name)
            ai.fiesta_humano_hablo(cid)
            if content and cid not in ai.get_ignored_channels(gid):
                ai.save_guild_message(gid, cid, msg.author.display_name, "user", content, is_ai=False)
                ai.save_channel_mapping(gid, cid, msg.channel.name)

            inv = data.get("invoked")
            if inv is not None:                                     # "!max ..."
                return await self._invocado(ai, msg, inv)

            if msg.dm:                                               # mensaje directo: todo texto va a la IA, sin necesidad de mencionarla
                if content: await ai.process_ai_request(msg, content)
                return
            tts = self.bot.get_cog("TTS")                           # lector de mensajes en la sala de voz (si está activado)
            if tts is not None and self.vc is not None:
                try: await tts.on_message(msg)
                except Exception as e: logger.warning(f"[Maxenger] TTS falló: {type(e).__name__}: {e}")

            menciones = [int(x) for x in (m.get("mentions") or [])]
            reply = m.get("reply") or {}
            es_reply_al_bot = bool(reply) and not reply.get("deleted") and int(reply.get("sender_id") or 0) == self.bot_user_id
            if self.bot_user_id in menciones or es_reply_al_bot:     # @Maxia o respuesta a un mensaje suyo
                prompt = re.sub(rf"<@!?{self.bot_user_id}>", "", content).strip() or content
                return await ai.process_ai_request(msg, prompt)

            if content and re.search(r"\bmax\s*-?\s*ia\b", content, re.IGNORECASE):   # lo nombraron sin arrobarlo
                return await ai.maybe_respond_to_name_mention(msg, gid, cid)
            if content and ai.get_ambient_mode(gid):                 # modo ambiental / fiesta (si está activo)
                if ai.fiesta_activo(gid): await ai.fiesta_on_humano(msg, gid, cid)
                else: await ai.handle_ambient_activity(msg, gid, cid)
        except Exception as e:
            logger.error(f"❌ [Maxenger] Error procesando mensaje: {type(e).__name__}: {e!r}")

    async def _cmd_vinculo(self, msg, nombre, args):
        mx = msg.author._mx_id
        dc_actual = LINKS.discord_for(mx)
        if nombre == "desvincular":
            ok = LINKS.unlink_mx(mx)
            return await msg.channel.send("🔓 Listo, ya no se comparte tu memoria con Discord. En Maxenger Maxia te trata como cuenta aparte." if ok
                                          else "No tenías ninguna cuenta de Discord vinculada.", reply_to=msg)
        arg = args.strip()
        if not arg:
            if dc_actual:
                return await msg.channel.send(f"✅ Tu cuenta de Maxenger (id {mx}) está vinculada con la de Discord {dc_actual}: Maxia comparte tu memoria en los dos lados. Para quitarlo: `!max desvincular`.", reply_to=msg)
            return await msg.channel.send(
                f"🔗 Para sincronizar tu memoria con Discord:\n1) Tu id de Maxenger es **{mx}**.\n"
                f"2) Aquí escribe `!max vincular <tu id de Discord>`. {AYUDA_ID_DISCORD}\n"
                f"3) En Discord escribe `!max vincular {mx}`.\nCuando los dos lados coincidan quedan vinculadas.", reply_to=msg)
        if not RE_DISCORD_ID.match(arg):
            return await msg.channel.send(f"Eso no parece un id de Discord (son 17 a 19 números). {AYUDA_ID_DISCORD}", reply_to=msg)
        estado, dato = LINKS.claim_from_mx(mx, int(arg))
        await msg.channel.send(textos_vinculo("mx", estado, dato, mx, arg), reply_to=msg)

    async def agregar_desde_ia(self, msg, canciones):
        """Tool agregar_canciones_musica de la IA, en la sala de voz de Maxenger de quien lo pidió."""
        return await agregar_canciones(self, msg, canciones)

    async def _ayuda(self, msg, args):
        """!max help [comando]: los comandos reales que funcionan en Maxenger."""
        if args.strip():
            e = ayuda_comando(self.bot, self._compatible, args.strip())
            if e is None: return await msg.channel.send(f"No encontré el comando `{args.strip()}`. Usa `!max help` para ver la lista.", reply_to=msg)
            return await msg.channel.send(embed=e, reply_to=msg)
        embeds = ayuda_general(self.bot, self._compatible)
        await msg.channel.send("📖 **Comandos de MaxIA** — escribe `!max help <comando>` para ver cómo se usa. "
                               "También puedes hablarme normal: `!max hola` o mencionándome.", reply_to=msg)
        for i in range(0, len(embeds), 5): await msg.channel.send(embeds=embeds[i:i + 5])

    async def _invocado(self, ai, msg, inv):
        raw, nombre = (inv.get("raw") or "").strip(), inv.get("command")
        if not raw and not msg.attachments:
            return
        if nombre in PROPIOS:
            return await self._cmd_vinculo(msg, nombre, inv.get("args") or "")
        if nombre in ("help", "ayuda") and self.bot.get_command("help") is None:      # sin cog Help: lista sencilla
            return await self._ayuda(msg, inv.get("args") or "")
        if nombre in MUSICA:          # música: se reproduce en la sala de voz de Maxenger (no usa el reproductor de Discord)
            return await self._musica(msg, MUSICA[nombre], inv.get("args") or "")
        cmd, texto = self._resolver(raw) if nombre else (None, raw)
        print(f"[Maxenger] !max {raw[:40]!r} -> {'IA (texto libre)' if cmd is None else 'comando ' + cmd.qualified_name}")
        if cmd is None:                                  # texto libre: es para la IA (igual que en Discord)
            return await ai.process_ai_request(msg, raw)
        enviar = lambda t: msg.channel.send(t, reply_to=msg)
        if not self._compatible(cmd) or (isinstance(cmd, commands.Group) and not cmd.invoke_without_command):
            if isinstance(cmd, commands.Group) and self._compatible(cmd):
                subs = ", ".join(sorted(c.name for c in cmd.commands if not c.hidden))
                return await enviar(f"Usa un subcomando: `!max {cmd.qualified_name} <{subs or '...'}>`")
            return await enviar(SOLO_DISCORD)
        await msg.guild.cargar()                         # roles, miembros y permisos reales de la fiesta
        msg.guild.equipar(msg.author)
        c = next((c for c in msg.guild.channels if c._conv == msg.channel._conv), None)
        if c is not None: msg.channel._channel_id, msg.channel.position = c._channel_id, c.position
        ctx = MxCtx(msg, cmd, cmd.cog, self.bot)
        ctx._mx_filtro = lambda c: self._compatible(c) or c.name in MUSICA or c.name in PROPIOS      # el panel !max help solo muestra lo que funciona aquí
        # 1) Permisos y checks: los mismos que en Discord (el usuario vinculado se reconoce por su id de Discord, p. ej. is_owner)
        try:
            for c in [*reversed(cmd.parents), cmd]:
                ctx.command = c
                if not await c.can_run(ctx):
                    return await enviar(SIN_PERMISO)
        except commands.CheckFailure:
            return await enviar(SIN_PERMISO)
        except Exception as e:                           # un check que necesita cosas reales de Discord
            logger.warning(f"[Maxenger] Check de {cmd.name} no aplicable: {type(e).__name__}: {e!r}")
            return await enviar(SOLO_DISCORD)
        finally:
            ctx.command = cmd
        # 2) Argumentos
        try:
            args, kwargs = parsear_args(list(cmd.clean_params.values()), texto, lambda t: msg.guild.equipar(self._usuario(t)), msg.channel)
        except ValueError as e:
            falta = f" (revisa **{e}**)" if str(e) else ""
            return await enviar(f"❌ Faltan datos o no tienen el formato correcto{falta}. Uso: `{uso_comando(cmd)}`")
        ctx.args, ctx.kwargs = args, kwargs
        # 3) Cooldown (si el comando tiene) y ejecución
        try:
            cmd._prepare_cooldowns(ctx)
        except commands.CommandOnCooldown as e:
            return await enviar(f"⏳ Espera {e.retry_after:.0f}s para volver a usar `!max {cmd.qualified_name}`.")
        except Exception:
            pass
        try:
            if cmd.cog is not None:
                await discord.utils.maybe_coroutine(cmd.cog.cog_before_invoke, ctx)
            await cmd.callback(*([cmd.cog] if cmd.cog is not None else []), ctx, *args, **kwargs)
        except commands.CommandError as e:
            await enviar(f"❌ {e}")
        except Exception as e:
            logger.error(f"❌ [Maxenger] Error en comando {cmd.qualified_name}: {type(e).__name__}: {e!r}")
            await enviar(f"❌ Error: {e}")