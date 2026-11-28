"""Vínculo de cuentas Discord <-> Maxenger (memoria compartida)."""
from .comun import *

# ---------- Vínculo de cuentas (sincronizar la memoria entre Discord y Maxenger) ----------
# Se vincula cuando AMBOS lados lo piden: la cuenta de Maxenger pega el id de Discord y la cuenta de Discord pega el
# id de Maxenger. Como cada comando lo ejecuta la cuenta real de cada plataforma, nadie puede vincularse a otra persona.
# Ya vinculados, Maxia trata a la persona de Maxenger con su id de Discord, así que comparte TODA su memoria de usuario.
LINKS_FILE = Path(os.getenv("MAXENGER_LINKS_FILE") or Path(__file__).resolve().parent.parent / "maxenger_links.json")
SILENCIOS_FILE = Path(os.getenv("MAXENGER_SILENCIOS_FILE") or Path(__file__).resolve().parent.parent / "maxenger_silencios.json")
PENDING_TTL = 60 * 60   # una hora para confirmar desde el otro lado


class LinkStore:
    def __init__(self, path):
        self.path = Path(path)
        self.links = {}        # id Maxenger (str) -> id Discord (int)
        self.pending_mx = {}   # id Maxenger (str) -> {"discord_id": int, "ts": float}
        self.pending_dc = {}   # id Discord (str)  -> {"mx_id": int, "ts": float}
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self.links = {str(k): int(v) for k, v in (d.get("links") or {}).items()}
            self.pending_mx = d.get("pending_mx") or {}
            self.pending_dc = d.get("pending_dc") or {}
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"⚠️ Maxenger: no se pudo leer {self.path.name}: {e}")

    def _save(self):
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"links": self.links, "pending_mx": self.pending_mx, "pending_dc": self.pending_dc}, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception as e:
            print(f"⚠️ Maxenger: no se pudo guardar {self.path.name}: {e}")

    def _purge(self):
        now = time.time()
        self.pending_mx = {k: v for k, v in self.pending_mx.items() if now - float(v.get("ts", 0)) < PENDING_TTL}
        self.pending_dc = {k: v for k, v in self.pending_dc.items() if now - float(v.get("ts", 0)) < PENDING_TTL}

    def discord_for(self, mx_id):
        try: return self.links.get(str(int(mx_id)))
        except (TypeError, ValueError): return None

    def mx_for(self, discord_id):
        for k, v in self.links.items():
            if v == int(discord_id): return int(k)
        return None

    def _join(self, mx, dc):
        self.links[str(mx)] = int(dc)
        self.pending_mx.pop(str(mx), None)
        self.pending_dc.pop(str(dc), None)
        self._save()
        return "linked", None

    def claim_from_mx(self, mx, dc):
        """Una cuenta de Maxenger dice 'mi Discord es dc'. Devuelve (estado, dato)."""
        mx, dc = int(mx), int(dc)
        self._purge()
        if self.links.get(str(mx)) == dc: return "already", None
        if str(mx) in self.links: return "conflict_self", self.links[str(mx)]
        if self.mx_for(dc) is not None: return "conflict_other", None
        self.pending_mx[str(mx)] = {"discord_id": dc, "ts": time.time()}
        p = self.pending_dc.get(str(dc))
        if p and int(p.get("mx_id", -1)) == mx: return self._join(mx, dc)
        self._save()
        return "pending", None

    def claim_from_discord(self, dc, mx):
        """Una cuenta de Discord dice 'mi Maxenger es mx'."""
        dc, mx = int(dc), int(mx)
        self._purge()
        if self.links.get(str(mx)) == dc: return "already", None
        if self.mx_for(dc) is not None: return "conflict_self", self.mx_for(dc)
        if str(mx) in self.links: return "conflict_other", None
        self.pending_dc[str(dc)] = {"mx_id": mx, "ts": time.time()}
        p = self.pending_mx.get(str(mx))
        if p and int(p.get("discord_id", -1)) == dc: return self._join(mx, dc)
        self._save()
        return "pending", None

    def unlink_mx(self, mx):
        had = self.links.pop(str(int(mx)), None) is not None
        self.pending_mx.pop(str(int(mx)), None)
        self._save()
        return had

    def unlink_discord(self, dc):
        dc = int(dc)
        gone = [k for k, v in self.links.items() if v == dc]
        for k in gone: self.links.pop(k, None)
        self.pending_dc.pop(str(dc), None)
        self._save()
        return bool(gone)


LINKS = LinkStore(LINKS_FILE)
RE_DISCORD_ID = re.compile(r"^\d{15,20}$")
RE_MX_ID = re.compile(r"^\d{1,9}$")
AYUDA_ID_DISCORD = "En Discord: Ajustes → Avanzado → Modo desarrollador, y luego clic derecho en tu perfil → Copiar ID de usuario."


def textos_vinculo(lado, estado, dato, yo, otro):
    """Respuestas del comando 'vincular'. lado = 'mx' (se escribe en Maxenger) o 'dc' (en Discord);
    yo = id de esta cuenta, otro = id que pegó la persona."""
    donde_falta = "Discord" if lado == "mx" else "Maxenger"
    cmd_otro = f"`!max vincular {yo}`"
    if estado == "linked":
        return "✅ ¡Listo! Ahora Maxia te reconoce igual en Maxenger y en Discord, y comparte tu memoria en los dos lados. Para quitarlo: `!max desvincular`."
    if estado == "already":
        return "Ya estaban vinculadas estas dos cuentas :v"
    if estado == "pending":
        return (f"⏳ Anotado. Falta confirmar desde {donde_falta}: con la cuenta {otro} escribe allá {cmd_otro}. "
                "Dura 1 hora, y solo cuenta si lo hace esa misma cuenta (así nadie puede vincularse a ti sin que tú lo apruebes).")
    if estado == "conflict_self":
        return f"Esta cuenta ya está vinculada con otra (id {dato}). Primero escribe `!max desvincular`."
    return "Ese id ya está vinculado con otra cuenta. Si es tuyo, quien lo vinculó debe escribir `!max desvincular` desde allá; si no, revisa que el id sea el correcto."


