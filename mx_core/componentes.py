"""Botones, menús, formularios e interacciones; mensajes enviados por el bot."""
from .comun import *

class _Escribiendo:
    def __init__(self, canal): self.canal = canal
    async def __aenter__(self):
        await self.canal._bridge.mx_typing(self.canal._conv, True)
    async def __aexit__(self, *a):
        await self.canal._bridge.mx_typing(self.canal._conv, False)


# ======== Componentes (botones / menús / formularios) e interacciones ========
_SIN = object()
_EST = {discord.ButtonStyle.primary: 1, discord.ButtonStyle.secondary: 2, discord.ButtonStyle.success: 3,
        discord.ButtonStyle.danger: 4, discord.ButtonStyle.link: 5}


def _emoji_txt(e):
    if not e: return None
    if isinstance(e, str): return e
    return getattr(e, "name", None) if getattr(e, "id", None) else str(e)


def vista_a_filas(view):
    """discord.ui.View -> filas de componentes de Maxenger (máx. 5 filas, 5 botones o 1 menú por fila)."""
    if view is None: return []
    filas = {}
    for it in getattr(view, "children", []):
        if isinstance(it, discord.ui.Button):
            d = {"type": "button", "label": it.label or "", "emoji": _emoji_txt(it.emoji), "disabled": bool(it.disabled)}
            if it.url: d.update(style=5, url=it.url)
            else: d.update(style=_EST.get(it.style, 2), custom_id=it.custom_id or f"v{id(it)}")
        elif isinstance(it, discord.ui.Select):
            d = {"type": "select", "custom_id": it.custom_id, "placeholder": it.placeholder, "disabled": bool(it.disabled),
                 "min_values": it.min_values, "max_values": it.max_values,
                 "options": [{"label": o.label, "value": o.value, "description": o.description, "emoji": _emoji_txt(o.emoji), "default": o.default} for o in it.options]}
        else: continue
        fila = it.row if it.row is not None else (max(filas) if filas else 0)
        while fila in filas and (len(filas[fila]) >= 5 or any(x["type"] == "select" for x in filas[fila]) or d["type"] == "select"): fila += 1
        filas.setdefault(fila, []).append(d)
    return [filas[k] for k in sorted(filas)][:5]


class MxRespuesta:
    """interaction.response"""
    def __init__(self, it): self.it, self._hecha = it, False
    def is_done(self): return self._hecha
    async def defer(self, *a, **k): self._hecha = True
    async def send_message(self, content=None, *, embed=None, embeds=None, view=None, ephemeral=False, **kw):
        self._hecha = True
        return await self.it._enviar(content, embed, embeds, view, ephemeral)
    async def edit_message(self, *, content=_SIN, embed=_SIN, embeds=_SIN, view=_SIN, **kw):
        self._hecha = True
        await self.it._editar(content, embed, embeds, view)
    async def send_modal(self, modal):
        self._hecha = True
        await self.it._modal(modal)


class MxSeguimiento:
    """interaction.followup"""
    def __init__(self, it): self.it = it
    async def send(self, content=None, *, embed=None, embeds=None, view=None, ephemeral=False, **kw):
        return await self.it._enviar(content, embed, embeds, view, ephemeral)


class MxPopup:
    """Mensaje privado (ephemeral) ya enviado: se puede editar."""
    def __init__(self, it, popup_id): self.it, self.popup_id, self.id = it, popup_id, 0
    async def edit(self, *, content=_SIN, embed=_SIN, embeds=_SIN, view=_SIN, **kw):
        await self.it._editar(content, embed, embeds, view, popup_id=self.popup_id)
    async def delete(self, **kw): pass


class MxInteraction:
    """Imita a discord.Interaction para los botones/menús/formularios del bot."""
    def __init__(self, bridge, d, canal, user, mensaje=None):
        self._b, self._d = bridge, d
        self.user = self.author = user
        self.channel, self.guild = canal, canal.guild
        self.channel_id, self.guild_id = canal.id, canal.guild.id
        self.message = mensaje
        self.client = bridge.bot
        self.data = {"custom_id": d.get("custom_id"), "values": d.get("values")}
        self.response, self.followup = MxRespuesta(self), MxSeguimiento(self)
        self.type = discord.InteractionType.component
        self.locale = "es-ES"
        self.id = int(time.time() * 1000)
        self._popup = d.get("popup_id")
        self._uid = int(user._mx_id) if hasattr(user, "_mx_id") else int(d.get("user", {}).get("id") or 0)
        self._ultimo = None

    def _datos(self, content, embed, embeds, view):
        lista = ([embed] if embed not in (None, _SIN) else []) + list(embeds if embeds not in (None, _SIN) else [])
        r = {"user_id": self._uid, "conversation_id": self.channel._conv,
             "text": RE_EMOJI_DC.sub(r":\1:", str(content)).strip() if content not in (None, _SIN) else "",
             "embeds": [x for x in (embed_a_dict(e) for e in lista) if x][:5]}
        if view is not _SIN: r["components"] = vista_a_filas(view)
        return r

    async def _enviar(self, content, embed, embeds, view, ephemeral):
        if not ephemeral:                         # público: va al chat como mensaje normal
            return await self.channel.send(content, embed=embed, embeds=embeds, view=view)
        r = self._datos(content, embed, embeds, view)
        ack = await self._b.mx_call("interaction:reply", r)
        pid = ack.get("popup_id") if ack.get("ok") else None
        if pid and view is not None: self._b.registrar_vista(view, None, popup=pid, uid=self._uid)
        return MxPopup(self, pid)

    async def _editar(self, content, embed, embeds, view, popup_id=None):
        pid = popup_id or self._popup
        if pid:                                   # estaba en una ventana privada: se reemplaza esa ventana
            r = self._datos(content, embed, embeds, view)
            r["popup_id"] = pid
            if view is _SIN: r.setdefault("components", [])
            await self._b.mx_call("interaction:reply", r)
            if view not in (None, _SIN): self._b.registrar_vista(view, None, popup=pid, uid=self._uid)
        elif self.message is not None:
            kw = {}
            if embed not in (None, _SIN): kw["embed"] = embed
            if embeds not in (None, _SIN): kw["embeds"] = embeds
            await self.message.edit(None if content is _SIN else content, view=view, **kw)

    async def edit_original_response(self, *, content=_SIN, embed=_SIN, embeds=_SIN, view=_SIN, **kw):
        await self._editar(content, embed, embeds, view)

    async def _modal(self, modal):
        campos = []
        for it in modal.children:
            if isinstance(it, discord.ui.TextInput):
                campos.append({"id": it.custom_id, "label": it.label or "Campo", "placeholder": it.placeholder or "", "value": it.default or "",
                               "paragraph": it.style == discord.TextStyle.paragraph, "required": bool(it.required), "max_length": it.max_length or 4000})
        cid = modal.custom_id
        self._b.modales[f"{self._uid}:{cid}"] = (modal, self)
        await self._b.mx_call("interaction:modal", {"user_id": self._uid, "conversation_id": self.channel._conv, "custom_id": cid,
                                                    "title": modal.title or "Formulario", "fields": campos})


class MxSent:
    def __init__(self, bridge, conv, raw_id, texto, autor):
        self._bridge, self._conv, self._mx_id = bridge, conv, raw_id
        self.id = MX_OFFSET + raw_id
        self.content = texto
        self.author = autor
        self.attachments = []
    async def edit(self, content=None, embed=None, embeds=None, view=_SIN, **kw):
        """Como en Discord: embed=/embeds= reemplazan los embeds (embeds=[] los quita); sin ellos se dejan como están.
        view=<View> cambia los botones; view=None los quita."""
        lista = ([embed] if embed else []) + list(embeds or [])
        cambia_embeds = bool(lista) or embeds is not None
        if content is None and not cambia_embeds and view is _SIN: return self
        datos = {"conversation_id": self._conv, "message_id": self._mx_id,
                 "body": RE_EMOJI_DC.sub(r":\1:", str(content)).strip() if content is not None else self.content}
        if cambia_embeds: datos["embeds"] = [d for d in (embed_a_dict(e) for e in lista) if d]
        if view is not _SIN: datos["components"] = vista_a_filas(view)
        ack = await self._bridge.mx_call("message:edit", datos)
        if not ack.get("ok"): logger.warning(f"[Maxenger] message:edit falló: {ack.get('error')}")
        if ack.get("ok") and view not in (None, _SIN): self._bridge.registrar_vista(view, self)
        if not ack.get("ok") and "components" in datos:       # servidor sin botones: se reintenta sin ellos
            datos.pop("components")
            ack = await self._bridge.mx_call("message:edit", datos)
        if not ack.get("ok") and cambia_embeds:               # embed rechazado por el servidor: se manda como texto
            datos.pop("embeds")
            datos["body"] = "\n".join(p for p in [datos["body"]] + [embed_a_texto(e) for e in lista] if p)[:MAX_BODY]
            ack = await self._bridge.mx_call("message:edit", datos)
        if ack.get("ok") and content is not None: self.content = datos["body"]
        return self
    async def delete(self, **kw):
        await self._bridge.mx_call("message:delete", {"conversation_id": self._conv, "message_id": self._mx_id})
    async def add_reaction(self, emoji):
        await self._bridge.mx_reaccionar(self._conv, self._mx_id, emoji)


