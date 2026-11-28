"""
Hora actual para meterla en los prompts de la IA.

Antes la IA solo recibía la FECHA ("Hoy: domingo 18/10/2026") y la hora solo existía como una tool
(obtener_hora_actual) que casi nunca llamaba, así que adivinaba la hora por lo que decían en el chat
(por eso decía "ya es de noche" a las 12:25 pm). Ahora la hora real va en CADA petición.

Zona horaria: America/Mexico_City (Guadalajara). Se puede cambiar con ZONA_HORARIA en el .env
(ej. America/Lima). Si el sistema no trae la base de zonas horarias (en Windows hace falta
`pip install tzdata`), se usa UTC-6 fijo, que es la hora de México central desde que se quitó el
horario de verano; así no se rompe nada, solo no se ajustaría si cambias de zona.
"""
import os
from datetime import datetime, timedelta, timezone

_DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_ZONA_NOMBRE = os.getenv("ZONA_HORARIA", "America/Mexico_City")


def _zona():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(_ZONA_NOMBRE)
    except Exception:
        return timezone(timedelta(hours=-6))


def ahora_local() -> datetime:
    return datetime.now(_zona())


def momento_del_dia(h: int) -> str:
    if 5 <= h < 12:
        return "mañana"
    if 12 <= h < 19:
        return "tarde"
    if 19 <= h < 24:
        return "noche"
    return "madrugada"


def hora_actual_texto() -> str:
    """Ej.: 'HORA ACTUAL REAL: domingo 18/10/2026, 12:25 pm (mediodía/tarde)...'"""
    a = ahora_local()
    h12 = a.hour % 12 or 12
    ampm = "am" if a.hour < 12 else "pm"
    return (
        f"HORA ACTUAL REAL: {_DIAS[a.weekday()]} {a.day}/{a.month}/{a.year}, {h12}:{a.minute:02d} {ampm} "
        f"({a.strftime('%H:%M')}, {momento_del_dia(a.hour)}). Esa es la hora de verdad: úsala si hablan de la hora "
        "o del momento del día y NUNCA la adivines por lo que digan en el chat (alguien puede estar bromeando o mintiendo con la hora)."
    )
