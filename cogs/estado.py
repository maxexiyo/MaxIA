import os
import re
import random
import discord
from discord.ext import commands, tasks
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo

from google import genai

TZ = ZoneInfo("America/Mexico_City")

# Ajusta el modelo y la variable de entorno a como lo tengas en tu bot
MODELO_IA = "gemini-3.5-flash"
API_KEY = os.getenv("GEMINI_API_KEY")

PROMPT_IA = (
    "Eres Maxia, un bot de Discord creado por maxexiyo, con humor mexicano informal. "
    "Escribe 10 frases cortas y graciosas (máximo 60 caracteres cada una) para usar como "
    "estado del bot. Una por línea, sin numeración, sin comillas, puedes usar un emoji."
    
)


def tercer_domingo_junio(anio):
    """Día del Padre en México: tercer domingo de junio."""
    primero = date(anio, 6, 1)
    primer_domingo = primero + timedelta(days=(6 - primero.weekday()) % 7)
    return primer_domingo + timedelta(days=14)


# (fecha, emoji, nombre, ventana_en_dias, texto_cuando_es_hoy)
# fecha = (mes, dia) o una función que reciba el año y regrese un date
EVENTOS = [
    ((9, 16),  "🇲🇽", "el Grito de Independencia", 15, "🇲🇽 ¡Viva México! Hoy es el 16 de septiembre"),
    ((10, 31), "🎃", "Halloween",                   20, "🎃 ¡Feliz Halloween! (aunque yo no lo celebre :v)"),
    ((11, 2),  "💀", "el Día de Muertos",           20, "💀 ¡Feliz Día de Muertos!"),
    ((11, 19), "🧔", "el Día del Hombre",           10, "🧔 ¡Feliz Día del Hombre!"),
    ((12, 24), "🎄", "Nochebuena",                  24, "🎄 ¡Hoy es Nochebuena!"),
    ((1, 1),   "🎆", "Año Nuevo",                   31, "🎆 ¡Feliz Año Nuevo a todos!"),
    ((1, 6),   "👑", "el Día de Reyes",             6,  "👑 ¡Hoy es Día de Reyes!"),
    ((2, 14),  "💘", "San Valentín",                10, "💘 ¡Feliz San Valentín!"),
    ((3, 8),   "💜", "el Día de la Mujer",          10, "💜 ¡Feliz Día de la Mujer!"),
    ((4, 30),  "🎈", "el Día del Niño",             10, "🎈 ¡Feliz Día del Niño!"),
    ((5, 10),  "💐", "el Día de las Madres",        10, "💐 ¡Feliz Día de las Madres!"),
    (tercer_domingo_junio, "👔", "el Día del Padre", 10, "👔 ¡Feliz Día del Padre!"),
]


def fecha_en(fecha, anio):
    if callable(fecha):
        return fecha(anio)
    return date(anio, fecha[0], fecha[1])


class Estado(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.ia_textos = []
        self.cliente_ia = genai.Client(api_key=API_KEY) if API_KEY else None
        self.rotar.start()

    def cog_unload(self):
        self.rotar.cancel()

    # ---------- IA ----------
    async def pedir_a_ia(self, prompt):
        if not self.cliente_ia:
            raise RuntimeError("No hay GEMINI_API_KEY")
        resp = await self.cliente_ia.aio.models.generate_content(
            model=MODELO_IA,
            contents=prompt,
        )
        return resp.text or ""

    async def rellenar_ia(self):
        try:
            respuesta = await self.pedir_a_ia(PROMPT_IA)
            lineas = [
                re.sub(r'^[\-\*\d\.\)\s"]+|"+$', "", l).strip()
                for l in respuesta.splitlines()
            ]
            self.ia_textos = [l[:100] for l in lineas if l]
        except Exception as e:
            print(f"[Estado] La IA no respondió: {e}")

    # ---------- Fechas ----------
    def dias_para(self, fecha, hoy):
        """Días hasta la próxima vez que cae esa fecha (0 = hoy)."""
        meta = fecha_en(fecha, hoy.year)
        if meta < hoy:
            meta = fecha_en(fecha, hoy.year + 1)
        return (meta - hoy).days

    def reloj_año_nuevo(self, ahora):
        meta = datetime(ahora.year + 1, 1, 1, tzinfo=TZ)
        segs = max(int((meta - ahora).total_seconds()), 0)
        h, resto = divmod(segs, 3600)
        m, s = divmod(resto, 60)
        return f"🎆 {h:02d}:{m:02d}:{s:02d} para el Año Nuevo"

    def textos(self, hoy):
        lista = [
            "!max ayuda",
            "!max musica 📻",
            "!max para preguntar algo",
            "AAAAAAAYYYYYYY AYYYYYYYYYY",
            "Prueben maxenger la nueva pagina de mi creador maxenger.dpdns.org",
        ]

        # Cuenta para que llegue diciembre (septiembre a noviembre)
        if hoy.month in (9, 10, 11):
            d = (date(hoy.year, 12, 1) - hoy).days
            if d == 1:
                lista.append("❄️ Mañana llega diciembre")
            else:
                lista.append(f"❄️ Faltan {d} días para que llegue diciembre")

        if hoy.month == 12 and hoy.day == 1:
            lista.append("❄️ ¡Ya llegó diciembre!")

        # Eventos
        for fecha, emoji, nombre, ventana, msg_hoy in EVENTOS:
            d = self.dias_para(fecha, hoy)
            if d == 0:
                lista.append(msg_hoy)
            elif d <= ventana:
                if d == 1:
                    lista.append(f"{emoji} Mañana es {nombre}")
                else:
                    lista.append(f"{emoji} Faltan {d} días para {nombre}")

        return lista

    # ---------- Loop ----------
    @tasks.loop(seconds=30)
    async def rotar(self):
        ahora = datetime.now(TZ)

        # 31 de diciembre: solo el reloj, actualizando más seguido
        if ahora.month == 12 and ahora.day == 31:
            texto = self.reloj_año_nuevo(ahora)
            intervalo = 15
        else:
            texto = None
            # 1 de cada 3 veces usa un texto de la IA (si hay)
            if random.random() < 0.30:
                if not self.ia_textos:
                    await self.rellenar_ia()
                if self.ia_textos:
                    texto = self.ia_textos.pop(random.randrange(len(self.ia_textos)))
            if texto is None:
                texto = random.choice(self.textos(ahora.date()))
            intervalo = 60

        if self.rotar.seconds != intervalo:
            self.rotar.change_interval(seconds=intervalo)

        await self.bot.change_presence(
            activity=discord.CustomActivity(name=texto)
        )

    @rotar.before_loop
    async def antes(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Estado(bot))