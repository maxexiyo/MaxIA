"""
Puente Maxenger <-> MaxIA.

Conecta a MaxIA con Maxenger (chat-web) por Socket.IO (namespace /bots) SIN tocar el código de la IA:
cada mensaje de Maxenger se convierte en un "mensaje falso" (igual que hace slash_adapter.py con los /slash)
y se le entrega al mismo process_ai_request / a los mismos comandos que ya usas en Discord.

El código vive en la carpeta mx_core/ (dividido en módulos de menos de 1000 líneas); este archivo solo lo registra.
Variables en el .env:
    MAXENGER_URL=https://maxenger.dpdns.org
    MAXENGER_TOKEN=mxb_...            (el token que te dio Maxenger al crear el bot)
Si falta alguna, el puente se queda apagado y el bot de Discord funciona como siempre.
"""
from mx_core.puente import MaxengerBridge
from mx_core.enlace import MaxengerLink


async def setup(bot):
    await bot.add_cog(MaxengerBridge(bot))
    try:
        await bot.add_cog(MaxengerLink(bot))
    except Exception as e:       # p. ej. si otro cog ya usa el nombre "vincular": el puente sigue funcionando
        print(f"⚠️ Maxenger: no se pudieron registrar los comandos de Discord para vincular cuentas: {type(e).__name__}: {e}")
