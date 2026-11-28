"""Permisos, roles y usuarios de Maxenger con la forma que esperan los comandos de Discord."""
from .comun import *

class _SinPermisos:
    def __getattr__(self, _):
        return False


# ---------- Permisos y roles reales de la fiesta de Maxenger (se leen con party:get) ----------
_MX_FLAGS = {"send_messages": 1, "manage_messages": 2, "manage_channels": 4, "manage_roles": 8, "create_invites": 16,
             "kick_members": 32, "manage_party": 64, "administrator": 128, "manage_nicknames": 256,
             "view_audit_log": 512, "ban_members": 1024, "manage_invites": 2048}
# nombre del permiso en Discord -> permiso equivalente de Maxenger
_DC_A_MX = {"administrator": "administrator", "manage_guild": "manage_party", "manage_messages": "manage_messages",
            "manage_channels": "manage_channels", "manage_roles": "manage_roles", "kick_members": "kick_members",
            "ban_members": "ban_members", "moderate_members": "kick_members", "manage_nicknames": "manage_nicknames",
            "view_audit_log": "view_audit_log", "create_instant_invite": "create_invites", "manage_expressions": "manage_party",
            "manage_webhooks": "manage_party", "mention_everyone": "manage_messages", "send_messages": "send_messages",
            "read_messages": "send_messages", "view_channel": "send_messages", "read_message_history": "send_messages",
            "embed_links": "send_messages", "attach_files": "send_messages", "add_reactions": "send_messages",
            "use_external_emojis": "send_messages", "send_messages_in_threads": "send_messages"}


class MxPerms:
    """Permisos con los nombres de Discord (kick_members, moderate_members...) sobre los de Maxenger."""
    def __init__(self, valor=0, todo=False):
        self.value, self._todo = int(valor or 0), bool(todo)
    def __getattr__(self, nombre):
        if nombre.startswith("_"): raise AttributeError(nombre)
        if self._todo or self.value & _MX_FLAGS["administrator"]: return True
        k = _DC_A_MX.get(nombre)
        return bool(k and self.value & _MX_FLAGS[k])
    def __repr__(self): return f"<MxPerms {self.value}>"


@functools.total_ordering
class MxRole:
    def __init__(self, d):
        self.id = int(d.get("id") or 0)
        self.name = d.get("name") or "rol"
        self.position = int(d.get("position") or 0)
        self.permissions = MxPerms(d.get("permissions") or 0)
        self.is_default = bool(d.get("is_default"))
        self.managed = bool(d.get("bot_user_id"))
        self.mention = f"<@&{self.id}>"
        self.color = d.get("color")
    def __eq__(self, o): return isinstance(o, MxRole) and o.id == self.id
    def __lt__(self, o): return self.position < o.position
    def __hash__(self): return self.id


def _rol_base():
    return MxRole({"id": 0, "name": "@everyone", "position": 0, "is_default": True})


class MxUser:
    bot = False
    def __init__(self, raw_id, nombre, discord_id=None):
        self._mx_id = int(raw_id or 0)
        self.roles = []
        self.top_role = _rol_base()
        self.joined_at = None
        self.created_at = None
        self.activity = None
        self.activities = []
        self.voice = None
        self.status = "online"
        self.linked = bool(discord_id)
        # Vinculado: Maxia lo trata con su id de Discord (misma memoria). Si no: id propio de Maxenger, que no choca con los de Discord.
        self.id = int(discord_id) if discord_id else MX_OFFSET + self._mx_id
        self.display_name = nombre or f"usuario{self._mx_id}"
        self.name = self.display_name
        self.global_name = self.display_name
        self.mention = f"<@{self._mx_id}>"
        self.display_avatar = SimpleNamespace(url="")     # Maxenger no da avatar a los bots: URL vacía (se omite en los embeds)
        self.avatar = None
        self.dm_channel = None
        self.guild_permissions = MxPerms(0)
        self.guild = None
        self._es_dueno = False
        self._timeout_hasta = 0
    def __str__(self): return self.display_name
    def __eq__(self, o): return isinstance(o, MxUser) and o._mx_id == self._mx_id and self._mx_id != 0
    def __hash__(self): return hash(("mx", self._mx_id))

    # --- acciones de moderación (usan la API de Maxenger) ---
    async def send(self, content=None, *, embed=None, embeds=None, **k):
        """Mensaje directo: solo a quien comparte fiesta con el bot (lo exige el servidor de Maxenger)."""
        b = self.guild._bridge if self.guild is not None else None
        if b is None: raise RuntimeError("sin conexión con Maxenger")
        lista = ([embed] if embed else []) + list(embeds or [])
        ack = await b.mx_dm(self._mx_id, content, lista)
        if not ack.get("ok"): raise RuntimeError(ack.get("error") or "no pude mandar el mensaje directo")
    def _hasta(self):
        """Hasta cuándo (segundos) está suspendida: la suspensión real de Maxenger o, si el servidor es viejo, la simulada."""
        t = getattr(self, "_timeout_hasta", 0)
        if t and t > time.time(): return t
        return self.guild._bridge.silenciado(self.guild._mx_id, self._mx_id) if self.guild is not None else 0
    def is_timed_out(self):
        return self._hasta() > 0
    @property
    def timed_out_until(self):
        t = self._hasta()
        return datetime.fromtimestamp(t, timezone.utc) if t else None
    async def timeout(self, duracion, *, reason=None):
        """Suspende (o con None, quita la suspensión) usando member:timeout de Maxenger."""
        if self.guild is None: raise RuntimeError("sin fiesta")
        secs = 0 if duracion is None else (duracion.total_seconds() if hasattr(duracion, "total_seconds") else duracion)
        b = self.guild._bridge
        ack = await b.mx_call("member:timeout", {"party_id": self.guild._mx_id, "user_id": self._mx_id, "seconds": int(secs), "reason": reason})
        if ack.get("ok"):
            self._timeout_hasta = (ack.get("until") or 0) / 1000
            return
        if "permiso" in str(ack.get("error", "")).lower() or "rango" in str(ack.get("error", "")).lower() or "dueño" in str(ack.get("error", "")).lower():
            raise RuntimeError(ack.get("error"))
        b.silenciar(self.guild._mx_id, self._mx_id, secs)      # servidor sin member:timeout: se simula borrando lo que escriba
    async def edit(self, *, nick=None, reason=None, **kw):
        if self.guild is None: raise RuntimeError("sin fiesta")
        ack = await self.guild._bridge.mx_call("member:nick", {"party_id": self.guild._mx_id, "user_id": self._mx_id, "nickname": nick})
        if not ack.get("ok"): raise RuntimeError(ack.get("error") or "no pude cambiar el apodo")
    async def add_roles(self, *roles, reason=None):
        await self._cambiar_roles([r for r in roles], True)
    async def remove_roles(self, *roles, reason=None):
        await self._cambiar_roles([r for r in roles], False)
    async def _cambiar_roles(self, roles, poner):
        if self.guild is None: raise RuntimeError("sin fiesta")
        ids = {r.id for r in self.roles if not r.is_default}
        for r in roles: (ids.add if poner else ids.discard)(int(r.id))
        ack = await self.guild._bridge.mx_call("member:roles", {"party_id": self.guild._mx_id, "user_id": self._mx_id, "role_ids": sorted(ids)})
        if not ack.get("ok"): raise RuntimeError(ack.get("error") or "no pude cambiar los roles")


