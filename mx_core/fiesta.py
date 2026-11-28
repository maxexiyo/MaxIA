"""La fiesta (servidor) de Maxenger: miembros, roles, canales y acciones de moderación."""
from .comun import *
from .vinculos import LINKS
from .permisos import MxPerms, MxRole, MxUser, _rol_base

def MxChannel(*a, **k):
    from .mensajes import MxChannel as _C      # import perezoso: mensajes.py importa este módulo
    return _C(*a, **k)


class MxGuild:
    def __init__(self, raw_id, nombre, yo_id, bridge=None):
        self._bridge = bridge
        self._mx_id = int(raw_id or 0)
        self.id = MX_OFFSET + self._mx_id
        self.name = nombre or f"Fiesta {self._mx_id}"
        self.emojis = []
        self.members = []
        self.channels = []
        self.text_channels = []
        self.voice_channels = []
        self.roles = []
        self._yo = int(yo_id or 0)
        self.me = MxUser(yo_id, "MaxIA")
        self.me.id = MX_OFFSET + self._yo
        self.me.bot = True
        self.me.guild_permissions = MxPerms(0)
        self.owner_id = None
        self.owner = None
        self.system_channel = None
        self.member_count = None
        self._cargada = False
    @property
    def voice_client(self):
        return self._bridge.voice_client_para(self) if self._bridge is not None else None

    def get_member(self, _id):
        _id = int(_id)
        return next((m for m in self.members if m.id == _id or m._mx_id == _id), None)
    async def fetch_member(self, _id):
        m = self.get_member(_id)
        if m is None: raise LookupError("miembro no encontrado")
        return m
    def get_role(self, _id): return next((r for r in self.roles if r.id == int(_id)), None)
    def get_channel(self, _id):
        _id = int(_id)
        return next((c for c in self.channels if c.id == _id), None)

    async def cargar(self):
        """Trae miembros, roles y permisos reales de la fiesta (party:get) para que los comandos de moderación y permisos funcionen."""
        if self._cargada or not self._mx_id or self._bridge is None: return
        ack = await self._bridge.mx_call("party:get", {"party_id": self._mx_id})
        d = ack.get("party") if ack.get("ok") else None
        if not d:
            logger.warning(f"[Maxenger] party:get falló: {ack.get('error')}")
            return
        self._cargada = True
        self.name = d.get("name") or self.name
        self.owner_id = None
        self.roles = sorted((MxRole(r) for r in d.get("roles") or []), key=lambda r: r.position)
        por_id = {r.id: r for r in self.roles}
        base = next((r for r in self.roles if r.is_default), None) or _rol_base()
        self.members = []
        for m in d.get("members") or []:
            u = MxUser(m.get("id"), m.get("nickname") or m.get("name") or m.get("username"), LINKS.discord_for(m.get("id")))
            u.bot = bool(m.get("is_bot"))
            u.guild = self
            u._es_dueno = bool(m.get("is_owner"))
            u.roles = [base] + [por_id[i] for i in (int(x) for x in m.get("role_ids") or []) if i in por_id and not por_id[i].is_default]
            u.top_role = max(u.roles)
            v = 0
            for r in u.roles: v |= r.permissions.value
            u.guild_permissions = MxPerms(v, todo=u._es_dueno)
            u._timeout_hasta = (float(m.get('timed_out_until') or 0) / 1000) or 0     # suspensión real de Maxenger (ms -> s)
            if u._es_dueno: self.owner_id, self.owner = u.id, u
            self.members.append(u)
        self.member_count = len(self.members)
        yo = next((u for u in self.members if u._mx_id == self._yo), None)
        if yo is not None:
            self.me = yo
            self.me.id = MX_OFFSET + self._yo
        perms = (d.get("my") or {}).get("perms")
        if perms is not None: self.me.guild_permissions = MxPerms(perms)
        self.me.guild = self
        self.channels = []
        for i, c in enumerate(d.get("channels") or []):
            ch = MxChannel(self._bridge, self, c.get("conversation_id"), c.get("name"))
            ch._channel_id, ch.position, ch.kind, ch.category_id = c.get("id"), i, c.get("kind") or "text", c.get("category_id")
            self.channels.append(ch)
        self.text_channels = [c for c in self.channels if c.kind != "voice"]
        self.voice_channels = [c for c in self.channels if c.kind == "voice"]

    def equipar(self, u):
        """Le da a un usuario (p. ej. quien escribió) sus roles/permisos reales."""
        real = self.get_member(u._mx_id) if self._cargada else None
        if real is not None and real is not u:
            for k in ("roles", "top_role", "guild_permissions", "_es_dueno", "guild", "display_name", "name", "global_name", "bot", "_timeout_hasta"):
                setattr(u, k, getattr(real, k))
        else: u.guild = self
        return u

    async def ban(self, user, *, reason=None, delete_message_days=0, **kw):
        ack = await self._bridge.mx_call("member:ban", {"party_id": self._mx_id, "user_id": int(getattr(user, "_mx_id", None) or user), "reason": reason})
        if not ack.get("ok"): raise _Prohibido(ack.get("error") or "no pude banear")
    async def unban(self, user, *, reason=None):
        ack = await self._bridge.mx_call("member:unban", {"party_id": self._mx_id, "user_id": int(getattr(user, "_mx_id", None) or getattr(user, "id", user))})
        if not ack.get("ok"): raise _Prohibido(ack.get("error") or "no pude quitar el ban")
    async def kick(self, user, *, reason=None):
        ack = await self._bridge.mx_call("member:kick", {"party_id": self._mx_id, "user_id": int(getattr(user, "_mx_id", None) or user)})
        if not ack.get("ok"): raise _Prohibido(ack.get("error") or "no pude expulsar")
    async def create_text_channel(self, name, **kw):
        ack = await self._bridge.mx_call("channel:create", {"party_id": self._mx_id, "name": name, "kind": "text"})
        if not ack.get("ok"): raise _Prohibido(ack.get("error") or "no pude crear el canal")
        c = ack.get("channel")      # el servidor manda el id de la conversación (y channel_id = id del canal)
        conv = c.get("conversation_id") if isinstance(c, dict) else c
        if not conv: raise _Prohibido("Maxenger no devolvió el canal nuevo")
        ch = MxChannel(self._bridge, self, conv, ack.get("name") or name)
        ch._channel_id = ack.get("channel_id") or (c.get("id") if isinstance(c, dict) else None)
        ch.position = ack.get("position") or 0
        return ch


class _Prohibido(discord.Forbidden):
    def __init__(self, texto):
        Exception.__init__(self, texto)
        self.text, self.status, self.code = texto, 403, 0


