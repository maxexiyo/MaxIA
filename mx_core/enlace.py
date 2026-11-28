"""Lado de Discord del vínculo de cuentas: !max vincular / desvincular."""
from .comun import *
from .vinculos import LINKS, RE_MX_ID, textos_vinculo


class MaxengerLink(commands.Cog):
    """Lado de Discord del vínculo: !max vincular <id de Maxenger> y !max desvincular."""
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="vincular", description="Sincroniza tu memoria de MaxIA con tu cuenta de Maxenger")
    @app_commands.describe(id_maxenger="Tu id de Maxenger (te lo da el comando !max vincular en Maxenger)")
    async def vincular(self, ctx, id_maxenger: str = None):
        yo = ctx.author.id
        arg = (id_maxenger or "").strip()
        if not arg:
            mx = LINKS.mx_for(yo)
            if mx is not None:
                return await ctx.send(f"✅ Tu cuenta de Discord está vinculada con la de Maxenger id {mx}: Maxia comparte tu memoria en los dos lados. Para quitarlo: `!max desvincular`.", ephemeral=True)
            return await ctx.send(
                f"🔗 Para sincronizar tu memoria con Maxenger:\n1) Tu id de Discord es **{yo}**.\n"
                f"2) En Maxenger escribe `!max vincular {yo}` (ahí te dice tu id de Maxenger).\n"
                f"3) Aquí escribe `!max vincular <tu id de Maxenger>`.\nCuando los dos lados coincidan quedan vinculadas.", ephemeral=True)
        if not RE_MX_ID.match(arg):
            return await ctx.send("Eso no parece un id de Maxenger (es un número corto). Escribe `!max vincular` en Maxenger y ahí te lo dice.", ephemeral=True)
        estado, dato = LINKS.claim_from_discord(yo, int(arg))
        await ctx.send(textos_vinculo("dc", estado, dato, yo, arg), ephemeral=True)

    @commands.hybrid_command(name="desvincular", description="Quita la sincronización de memoria con Maxenger")
    async def desvincular(self, ctx):
        ok = LINKS.unlink_discord(ctx.author.id)
        await ctx.send("🔓 Listo, ya no se comparte tu memoria con Maxenger." if ok else "No tenías ninguna cuenta de Maxenger vinculada.", ephemeral=True)
