import subprocess
import sys
import asyncio

# Función para verificar e instalar dependencias automáticamente
def check_and_install(package, import_name=None):
    if import_name is None:
        import_name = package
    try:
        __import__(import_name)
    except ImportError:
        print(f"📦 Dependencia no encontrada: {package}. Instalando...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", package])
        print(f"✅ {package} instalado correctamente.")

check_and_install("discord.py", "discord")
check_and_install("python-dotenv", "dotenv")

import aiohttp
import discord
from discord.ext import commands
import os
from pathlib import Path
from dotenv import load_dotenv
import io
import logging
import time
import vigilante   # evita que un bloqueo deje todo el bot congelado (ver vigilante.py)

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

load_dotenv()
TOKEN = os.getenv('DISCORD_TOKEN')
# ID de tu server para que los slash commands aparezcan al instante (opcional, ponlo en el .env)
GUILD_ID = int(os.getenv('GUILD_ID', '0') or 0)

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.guilds = True

def get_prefix(bot, message):
    content = message.content
    if len(content) >= 4 and content[:4].lower() == '!max':
        prefix = content[:4]
        if len(content) > 4 and content[4] == ' ':
            prefix += ' '
        return commands.when_mentioned_or(prefix)(bot, message)
    return commands.when_mentioned(bot, message)

bot = commands.Bot(command_prefix=get_prefix, intents=intents, case_insensitive=True)

db_folder = Path(__file__).parent / 'database'
db_folder.mkdir(exist_ok=True)

async def load_cogs():
    """Cargar todos los cogs automáticamente"""
    cogs_path = Path(__file__).parent / 'cogs'
    cogs_path.mkdir(exist_ok=True)

    for filename in os.listdir(cogs_path):
        if filename.endswith('.py') and not filename.startswith('_'):
            cog_name = filename[:-3]
            try:
                await bot.load_extension(f'cogs.{cog_name}')
                logger.info(f'✅ Cog cargado: {cog_name}')
            except Exception as e:
                logger.error(f'❌ Error cargando {cog_name}: {e}')

_setup_hook_corrio = False

async def _setup_hook():
    """Carga los cogs y sincroniza los slash commands con Discord."""
    global _setup_hook_corrio
    _setup_hook_corrio = True
    await load_cogs()
    if GUILD_ID:
        # Aparecen al instante en tu server (para probar)
        guild = discord.Object(id=GUILD_ID)
        bot.tree.copy_global_to(guild=guild)
        synced = await bot.tree.sync(guild=guild)
        logger.info(f'🔄 {len(synced)} slash commands sincronizados en el server {GUILD_ID}')

bot.setup_hook = _setup_hook

@bot.event
async def on_ready():
    logger.info(f'🤖 Bot conectado como {bot.user}')
    await bot.change_presence(
        activity=discord.Activity(
            type=discord.ActivityType.watching,
            name='!max help'
        )
    )

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        pass
    elif isinstance(error, commands.MissingPermissions):
        await ctx.send('❌ No tienes permisos para usar este comando.')
    elif isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(f'❌ Faltan argumentos. Usa `!max help` para más info.')
    else:
        logger.error(f'Error: {error}')
        await ctx.send(f'❌ Error: {error}')

@bot.command(name="sync")
@commands.is_owner()
async def sync(ctx):
    """Sincroniza los slash commands de forma GLOBAL (solo el dueño). Puede tardar hasta 1h en verse."""
    n = await bot.tree.sync()
    await ctx.send(f"✅ {len(n)} comandos sincronizados (global, puede tardar hasta 1h)")

@bot.command(name="diagnostico")
@commands.is_owner()
async def diagnostico(ctx):
    """Qué está esperando cada tarea del bot (solo el dueño)."""
    texto = vigilante.volcar_tareas()
    logger.warning(f"[vigilante] diagnóstico pedido por {ctx.author}:\n{texto}")
    await ctx.send(file=discord.File(io.BytesIO(texto.encode("utf-8")), filename="tareas.txt"))

async def hay_internet() -> bool:
    """True si se puede llegar a Discord de verdad (DNS + TCP + TLS + HTTP). Cualquier respuesta HTTP, aunque sea
    un 429 o un 5xx, prueba que hay salida a internet; solo falla si no se logra ni conectar."""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as s:
            async with s.get("https://discord.com/api/v10/gateway"):
                return True
    except Exception:
        return False


async def esperar_internet():
    """Se queda esperando (sin tronar) hasta que haya internet. Si el teléfono pierde la red justo cuando el bot
    arranca, antes el login fallaba, main() terminaba con sys.exit(1) y NADIE lo volvía a levantar."""
    if await hay_internet():
        return
    logger.warning("🌐 Sin internet al arrancar: espero a que vuelva para iniciar sesión en Discord...")
    espera, desde, ultimo_aviso = 5, time.monotonic(), time.monotonic()
    while not await hay_internet():
        if time.monotonic() - ultimo_aviso >= 60:
            logger.warning(f"🌐 Sigo sin internet (llevo ~{time.monotonic() - desde:.0f}s esperando)")
            ultimo_aviso = time.monotonic()
        await asyncio.sleep(espera)
        espera = min(espera + 5, 30)
    logger.info(f"🌐 Internet de vuelta tras ~{time.monotonic() - desde:.0f}s")


async def iniciar_sesion():
    """bot.start() con reintentos SOLO para fallos de red/Discord al iniciar sesión (antes de que los cogs se
    carguen). Un token malo (LoginFailure) o cualquier otro error sí tumba el proceso. Una vez conectado,
    discord.py ya se reconecta solo."""
    espera = 5
    while True:
        await esperar_internet()
        try:
            await bot.start(TOKEN)   # los cogs se cargan solos en _setup_hook
            return
        except discord.LoginFailure:
            raise
        except (OSError, asyncio.TimeoutError, aiohttp.ClientError, discord.HTTPException, discord.GatewayNotFound) as e:
            if _setup_hook_corrio:
                raise                # ya se había iniciado sesión: repetir bot.start() recargaría los cogs
            logger.warning(f"No se pudo iniciar sesión en Discord ({type(e).__name__}: {str(e)[:120]}); "
                           f"reintento en {espera}s")
            await asyncio.sleep(espera)
            espera = min(espera * 2, 60)


async def main():
    from concurrent.futures import ThreadPoolExecutor
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=64))
    async with bot:
        await vigilante.iniciar(bot)
        await iniciar_sesion()

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info('Bot detenido.')
    except Exception as e:
        logger.error(f'Error fatal: {e}')
        sys.exit(1)