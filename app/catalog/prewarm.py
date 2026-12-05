"""Precalentamiento de la caché del catálogo (T4.6).

El catálogo (formularios, campos y valores de lista) se cachea con TTL, pero **la primera** vez que
un usuario pregunta se paga el viaje completo a SQL Server: medido en T1.6, el primer
`buscar_campo` en frío tardó **7,7 s** (D9). Como el catálogo cambia poco, se adelanta ese trabajo
al arranque.

**A quién se le precalienta:** a los usuarios que ya han usado el bot (los que tienen
conversaciones guardadas), no a todos los `cUsaChatbot='1'`. Dos motivos: el catálogo depende del
usuario (D36, un usuario con pocos registros ve menos campos), así que no se puede precalentar «el
del formulario»; y cargar el catálogo de toda la plantilla al arrancar sería caro y en vano. Si un
usuario nuevo entra, solo paga el primer turno: el bot funciona igual.

**Cuándo se ejecuta:** en el `lifespan`, **en segundo plano** y después de responder: el servicio
no puede tardar minutos en aceptar peticiones por adelantar una caché. Se precalienta también
justo después de cerrar una sesión por inactividad, que es el momento en que el usuario volverá a
preguntar.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog import service
from app.config import Settings
from app.db.models import Conversacion
from app.db.mssql import get_engine

_registro = structlog.get_logger("app.catalog.prewarm")


@dataclass(slots=True)
class ResultadoDePrecalentamiento:
    """Qué se adelantó (para poder registrarlo y probarlo)."""

    usuarios: int = 0
    formularios: int = 0
    campos: int = 0
    listas: int = 0
    segundos: float = 0.0
    errores: list[str] = field(default_factory=list)


async def usuarios_conocidos(sesion: AsyncSession, *, limite: int = 10) -> list[str]:
    """Usuarios que ya han usado el bot, del más reciente al más antiguo."""
    filas = (
        await sesion.execute(
            select(Conversacion.username)
            .group_by(Conversacion.username)
            .order_by(Conversacion.username)
            .limit(max(1, limite))
        )
    ).scalars()
    return [str(fila) for fila in filas]


def precalentar_usuario(username: str) -> tuple[int, int, int]:
    """Carga en caché el catálogo de un usuario. Devuelve `(formularios, campos, listas)`.

    Es **síncrona a propósito**: SQL Server se consulta desde el *threadpool* (igual que las
    tools), para no bloquear el bucle de eventos mientras se llenan las cachés.
    """
    engine = get_engine()
    formularios = service.formularios_habilitados_cache(username, engine=engine)
    campos = 0
    listas = 0
    for formulario in formularios:
        for campo in service.campos_de_formulario(formulario.cod_form, username, engine=engine):
            campos += 1
            if campo.tiene_lista:
                service.valores_de_lista_de_campo(
                    formulario.cod_form, username, campo.nombre_campo, engine=engine
                )
                listas += 1
        # Los estados del formulario también se resuelven al responder («¿cuántos RECHAZADOS?»).
        service.estados_de_formulario(formulario.cod_form, username, engine=engine)
    return len(formularios), campos, listas


async def precalentar(
    sesion: AsyncSession | None,
    settings: Settings,
    *,
    usuarios: list[str] | None = None,
    limite: int = 10,
) -> ResultadoDePrecalentamiento:
    """Adelanta el catálogo de los usuarios indicados (o de los conocidos) sin romper nada.

    Nunca propaga errores: es una mejora de latencia, y si SQL Server no responde el bot debe
    arrancar igual (responderá más lento en el primer turno, nada más).
    """
    from time import perf_counter

    inicio = perf_counter()
    resultado = ResultadoDePrecalentamiento()
    if not settings.prewarm_enabled:
        return resultado

    pendientes = usuarios
    if pendientes is None:
        if sesion is None:  # pragma: no cover - la API siempre pasa sesión
            return resultado
        pendientes = await usuarios_conocidos(sesion, limite=limite)

    for username in pendientes:
        try:
            formularios, campos, listas = await asyncio.to_thread(precalentar_usuario, username)
        except Exception as exc:
            _registro.warning(
                "precalentamiento_fallido", username=username, error=type(exc).__name__
            )
            resultado.errores.append(f"{username}: {type(exc).__name__}")
            continue
        resultado.usuarios += 1
        resultado.formularios += formularios
        resultado.campos += campos
        resultado.listas += listas

    resultado.segundos = round(perf_counter() - inicio, 3)
    _registro.info(
        "catalogo_precalentado",
        usuarios=resultado.usuarios,
        campos=resultado.campos,
        listas=resultado.listas,
        segundos=resultado.segundos,
        errores=len(resultado.errores),
    )
    return resultado
