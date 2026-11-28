"""Canal, mensaje y contexto (imitan discord.TextChannel / Message / Context)."""
from .comun import *
from .vinculos import LINKS
from .fiesta import MxGuild, _Prohibido
from .permisos import MxPerms, MxUser
from .componentes import MxSent, _Escribiendo, vista_a_filas
from .archivos import MxAttachment, subir_varios
from .voz_discord import MxVoiceChannel

class MxChannel:
    nsfw = False
    topic = None
    category = None
    def __init__(self, bridge, guild, conv, nombre):
        self._bridge, self.guild, self._conv = bridge, guild, int(conv)
        self.id = MX_OFFSET + self._conv
        self.name = nombre or f"canal{self._conv}"
        self._refs = {}
    position = 0
    kind = "text"
    category_id = None
    _channel_id = None
    @property
    def mention(self): return f"#{self.name}"
    def is_nsfw(self): return False
    def typing(self): return _Escribiendo(self)
    def permissions_for(self, m): return getattr(m, "guild_permissions", None) or MxPerms(0)
    async def history(self, limit=100, *, before=None, **k):
        """Mensajes recientes del canal (más nuevos primero), como channel.history() de Discord."""
        cursor, n = getattr(before, "_mx_id", None), 0
        while limit is None or n < limit:
            ack = await self._bridge.mx_call("messages:history", {"conversation_id": self._conv, "before_id": cursor, "limit": min(100, (limit - n) if limit else 100)})
            pag = ack.get("messages") or []
            if not pag: return
            for m in reversed(pag):
                yield MxMessage(self._bridge, {"message": m, "party_id": self.guild._mx_id, "party_name": self.guild.name, "channel_name": self.name})
                n += 1
                if limit is not None and n >= limit: return
            cursor = pag[0].get("id")
            if not ack.get("has_more"): return
    async def purge(self, *, limit=100, check=None, **kw):
        """Borra hasta `limit` mensajes del canal (los más nuevos primero)."""
        borrados = []
        async for m in self.history(limit=limit):
            if check is not None and not check(m): continue
            ack = await self._bridge.mx_call("message:delete", {"conversation_id": self._conv, "message_id": m._mx_id})
            if ack.get("ok"): borrados.append(m)
        return borrados
    async def clone(self, *, name=None, reason=None):
        nuevo = await self.guild.create_text_channel(name or self.name)
        if self.category_id and nuevo._channel_id:        # misma categoría que el original
            await nuevo.edit(category_id=self.category_id)
        return nuevo
    async def edit(self, *, name=None, position=None, category_id=None, reason=None, **kw):
        """Cambia nombre, posición o categoría del canal (channel:edit de Maxenger)."""
        if not self._channel_id: raise _Prohibido("canal sin id")
        d = {"party_id": self.guild._mx_id, "channel_id": int(self._channel_id)}
        if name is not None: d["name"] = name
        if position is not None: d["position"] = int(position)
        if category_id is not None: d["category_id"] = category_id
        ack = await self._bridge.mx_call("channel:edit", d)
        if not ack.get("ok"):
            if len(d) > 2: logger.warning(f"[Maxenger] channel:edit falló: {ack.get('error')}")
            return
        if name is not None: self.name = name
        if position is not None: self.position = int(position)
    async def delete(self, *, reason=None):
        if not self._channel_id: raise _Prohibido("canal sin id")
        ack = await self._bridge.mx_call("channel:delete", {"party_id": self.guild._mx_id, "channel_id": int(self._channel_id)})
        if not ack.get("ok"): raise _Prohibido(ack.get("error") or "no pude borrar el canal")
    async def fetch_message(self, msg_id):
        """Un mensaje del canal con todo (archivos incluidos), pidiéndolo a Maxenger."""
        mx = int(msg_id) - MX_OFFSET if int(msg_id) >= MX_OFFSET else int(msg_id)
        ack = await self._bridge.mx_call("message:get", {"conversation_id": self._conv, "message_id": mx})
        if ack.get("ok") and ack.get("message"):
            return MxMessage(self._bridge, {"message": ack["message"], "party_id": self.guild._mx_id, "party_name": self.guild.name, "channel_name": self.name})
        if msg_id in self._refs: return self._refs[msg_id]
        raise LookupError("mensaje no disponible")

    async def send(self, content=None, *, embed=None, embeds=None, reply_to=None, file=None, files=None, delete_after=None, view=None, components=None, **kw):
        lista = ([embed] if embed else []) + list(embeds or [])
        dicts = [d for d in (embed_a_dict(e) for e in lista) if d][:5]
        base = RE_EMOJI_DC.sub(r":\1:", str(content)).strip() if content else ""            # <:nombre:id> de Discord -> :nombre:
        adj = ([file] if file else []) + list(files or [])
        ids, spoilers = [], []
        if adj:      # se suben primero (REST /uploads) y sus ids viajan con el mensaje
            ids, spoilers, errores = await subir_varios(self._bridge, adj)
            if errores: base = "\n".join(p for p in [base, "📎 _no pude subir: " + "; ".join(errores) + "_"] if p)
        filas = components if components is not None else vista_a_filas(view)
        if not base and not dicts and not filas and not ids: return None
        reply_id = getattr(reply_to, "_mx_id", None)
        ultimo = None
        for i, trozo in enumerate(trocear(base) or [""]):
            datos = {"conversation_id": self._conv, "body": trozo}
            if dicts and i == 0: datos["embeds"] = dicts                  # el embed va con el primer pedazo
            if reply_id and i == 0: datos["reply_to_id"] = reply_id
            if ids and i == 0: datos["attachment_ids"], datos["spoiler_ids"] = ids, spoilers
            if filas and i == 0: datos["components"] = filas
            ack = await self._bridge.mx_call("message:send", datos)
            if not ack.get("ok") and "components" in datos:       # servidor sin botones: se manda sin ellos
                datos.pop("components")
                ack = await self._bridge.mx_call("message:send", datos)
            if not ack.get("ok") and "reply_to_id" in datos:      # el mensaje citado ya no existe: se manda sin cita
                datos.pop("reply_to_id")
                ack = await self._bridge.mx_call("message:send", datos)
            if not ack.get("ok") and "embeds" in datos:           # embed rechazado (o servidor sin embeds): se manda como texto
                datos.pop("embeds")
                datos["body"] = "\n".join(p for p in [trozo] + [embed_a_texto(e) for e in lista] if p)[:MAX_BODY]
                ack = await self._bridge.mx_call("message:send", datos)
            if not ack.get("ok"):
                logger.warning(f"[Maxenger] No se pudo enviar: {ack.get('error')}")
                continue
            ultimo = MxSent(self._bridge, self._conv, int(ack["id"]), datos["body"], self.guild.me)
            if "components" in datos and view is not None: self._bridge.registrar_vista(view, ultimo)
        if delete_after and ultimo is not None:
            self._bridge.tarea(self._borrar_luego(ultimo, float(delete_after)))
        return ultimo

    @staticmethod
    async def _borrar_luego(sent, segundos):
        await asyncio.sleep(segundos)
        try: await sent.delete()
        except Exception: pass


class _MxMsgBase:
    async def add_reaction(self, emoji):
        await self._bridge.mx_reaccionar(self._conv, self._mx_id, emoji)


class MxRefMessage(_MxMsgBase):
    """El mensaje al que respondió alguien (solo lo que Maxenger manda: autor y texto)."""
    def __init__(self, bridge, conv, reply, canal):
        self._bridge, self._conv, self._mx_id = bridge, conv, int(reply["id"])
        self.id = MX_OFFSET + self._mx_id
        self.author = MxUser(reply.get("sender_id"), reply.get("name"), LINKS.discord_for(reply.get("sender_id")))
        self.content = reply.get("body") or ""
        self.attachments = []
        self.channel = canal
        self.guild = canal.guild


class MxMessage(_MxMsgBase):
    """Imita lo mínimo de discord.Message (igual que SlashMessage) con lo que manda Maxenger."""
    def __init__(self, bridge, data):
        m = data["message"]
        sender = m.get("sender") or {}
        self._bridge = bridge
        self._mx_id = int(m["id"])
        self._conv = int(m["conversation_id"])
        self.id = MX_OFFSET + self._mx_id
        self.author = MxUser(m.get("sender_id"), sender.get("name"), LINKS.discord_for(m.get("sender_id")))
        self.dm = bool(data.get("dm"))
        self.guild = MxGuild(data.get("party_id"), data.get("party_name") or ("Mensajes directos" if self.dm else None), bridge.bot_user_id, bridge)
        if self.dm: self.guild.id = MX_OFFSET + 10**12 + int(m.get("sender_id") or 0)      # un "servidor" propio por persona: memoria separada en cada MD
        self.channel = MxChannel(bridge, self.guild, self._conv, data.get("channel_name") or ("MD" if self.dm else None))
        self.content = m.get("body") or ""
        self.clean_content = self.content
        self.attachments = [MxAttachment(bridge, a) for a in (m.get("attachments") or [])]      # fotos, audios, videos y archivos
        self.mentions = []
        self.role_mentions = []
        self.channel_mentions = []
        self.embeds = []
        self.stickers = []
        self.webhook_id = None
        self.reference = None
        self.voz = data.get("voice_conversation_id")     # sala de voz donde está quien escribió (para la música y el lector TTS)
        self._mx = True
        if self.voz: self.author.voice = SimpleNamespace(channel=MxVoiceChannel(bridge, self.guild, self.voz), self_mute=False, self_deaf=False, mute=False, deaf=False)
        self.created_at = datetime.now(timezone.utc)
        self.edited_at = None
        self.type = discord.MessageType.default
        reply = m.get("reply")
        if reply and reply.get("id") and not reply.get("deleted"):
            ref = MxRefMessage(bridge, self._conv, reply, self.channel)
            self.channel._refs[ref.id] = ref
            self.reference = SimpleNamespace(message_id=ref.id, resolved=None)

    async def reply(self, content=None, **kw):
        kw.pop("mention_author", None); kw.pop("reference", None)
        return await self.channel.send(content, reply_to=self, **kw)
    async def delete(self, **kw):
        await self._bridge.mx_call("message:delete", {"conversation_id": self._conv, "message_id": self._mx_id})


class MxCtx:
    """Contexto mínimo (imita commands.Context) para ejecutar un comando de MaxIA desde Maxenger."""
    def __init__(self, msg, cmd, cog, bot, args=None, kwargs=None):
        self.bot, self.message, self.command, self.cog = bot, msg, cmd, cog
        self.author, self.guild, self.channel = msg.author, msg.guild, msg.channel
        self.me = msg.guild.me
        self.prefix = "!max "
        self.clean_prefix = "!max "
        self.invoked_with = cmd.name
        self.invoked_parents = []
        self.invoked_subcommand = None
        self.subcommand_passed = None
        self.args, self.kwargs = list(args or []), dict(kwargs or {})
        self.interaction = None      # no es un /slash: los comandos usan la rama del mensaje normal
        self.valid = True
        self.failed = False
        self.permissions = getattr(msg.author, "guild_permissions", None) or MxPerms(0)
        self.bot_permissions = msg.guild.me.guild_permissions
    @property
    def voice_client(self): return self.guild.voice_client
    async def send(self, content=None, **kw):
        return await self.channel.send(content, **kw)
    async def reply(self, content=None, **kw):
        kw.pop("mention_author", None)
        return await self.channel.send(content, reply_to=self.message, **kw)
    async def defer(self, **kw): pass
    async def send_typing(self): await self.channel._bridge.mx_typing(self.channel._conv, True)
    async def fetch_message(self, msg_id): return await self.channel.fetch_message(msg_id)
    def typing(self): return self.channel.typing()