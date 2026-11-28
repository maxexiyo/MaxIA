"""De texto de Maxenger a los tipos que pide cada comando."""
from .comun import *

# ---------- Argumentos: de texto de Maxenger a los tipos que pide cada comando ----------
def _tipo(anot):
    """Clasifica la anotación de un parámetro. None = no se puede construir desde Maxenger (Role, Attachment, Greedy...)."""
    if anot in (inspect.Parameter.empty, str): return "str"
    if anot is int: return "int"
    if anot is float: return "float"
    if anot is bool: return "bool"
    origen = typing.get_origin(anot)
    if origen is typing.Annotated: return _tipo(typing.get_args(anot)[0])
    if origen is typing.Literal: return ("lit", typing.get_args(anot))
    if origen is typing.Union or (hasattr(types, "UnionType") and origen is types.UnionType):
        reales = [a for a in typing.get_args(anot) if a is not type(None)]
        tipos = [_tipo(a) for a in reales]
        return tipos[0] if tipos and all(t is not None for t in tipos) else None
    try:
        if isinstance(anot, type):
            if issubclass(anot, (discord.Member, discord.User)): return "user"
            if issubclass(anot, (discord.TextChannel, discord.abc.GuildChannel)): return "canal"
    except TypeError:
        pass
    if anot in (discord.abc.User, discord.abc.Messageable): return "user" if anot is discord.abc.User else "canal"
    return None


def _convertir(tipo, texto, usuario=None, canal=None):
    if tipo == "str": return texto
    if tipo == "int": return int(texto)
    if tipo == "float": return float(texto.replace(",", "."))
    if tipo == "bool":
        t = texto.lower()
        if t in ("1", "true", "si", "sí", "on", "yes", "y"): return True
        if t in ("0", "false", "no", "off", "n"): return False
        raise ValueError(texto)
    if tipo == "user": return usuario(texto)
    if tipo == "canal": return canal
    if isinstance(tipo, tuple):      # Literal
        for v in tipo[1]:
            if str(v).lower() == texto.lower(): return v
        raise ValueError(texto)
    raise ValueError(texto)


def _siguiente(resto):
    """Saca la siguiente palabra (o frase entre comillas, como hace discord.py)."""
    resto = resto.lstrip()
    if not resto: return None, ""
    if resto[0] in '"\u201c':
        i = resto.find('"' if resto[0] == '"' else "\u201d", 1)
        if i != -1: return resto[1:i], resto[i + 1:]
    mt = re.match(r"(\S+)\s*(.*)$", resto, re.S)
    return mt.group(1), mt.group(2)


def uso_comando(cmd):
    partes = [f"!max {cmd.qualified_name}"]
    for p in cmd.clean_params.values():
        partes.append(f"<{p.name}>" if p.default is p.empty else f"[{p.name}]")
    return " ".join(partes)


def parsear_args(params, texto, usuario=None, canal=None):
    """Reparte el texto entre los parámetros del comando (igual que discord.py): los normales toman una palabra
    (o una frase entre comillas), *args toma todas las que queden y el de 'resto' (*, texto) toma todo lo demás.
    Devuelve (args, kwargs). Lanza ValueError(nombre) si falta uno obligatorio o no se pudo convertir."""
    resto, args, kwargs = (texto or "").strip(), [], {}
    for p in params:
        tipo = _tipo(p.annotation)
        try:
            if p.kind is p.KEYWORD_ONLY:
                val, resto = resto.strip(), ""
                if val: kwargs[p.name] = _convertir(tipo, val, usuario, canal)
                elif p.default is p.empty: raise ValueError(p.name)
            elif p.kind is p.VAR_POSITIONAL:
                while True:
                    val, resto = _siguiente(resto)
                    if val is None: break
                    args.append(_convertir(tipo, val, usuario, canal))
            else:
                val, resto = _siguiente(resto)
                if val is not None: args.append(_convertir(tipo, val, usuario, canal))
                elif p.default is p.empty: raise ValueError(p.name)
                else: args.append(p.default)
        except ValueError:
            raise ValueError(p.name)
        except Exception:
            raise ValueError(p.name)
    return args, kwargs


