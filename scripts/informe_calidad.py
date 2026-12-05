"""Informe de calidad del asistente a partir de lo que ya se guarda (T7.2).

No añade servicios: lee la **auditoría de tools** (`auditoria_tool`) y los **mensajes** de
PostgreSQL, y saca en una pantalla lo que hace falta para decidir:

- **Rendimiento por tool**: llamadas, errores y percentiles de latencia (p50/p95) — qué optimizar y
  qué está empezando a fallar.
- **Volumen y coste**: turnos, ejecuciones de tool y tokens (prompt/completion) del periodo.
- **Calidad percibida**: cuántas respuestas acabaron en «no lo encuentro» y cuántas enseñaron algo
  interno (nombre técnico, fragmento del prompt o SQL), con unos pocos ejemplos.

Uso:
    python -m poetry run python -m scripts.informe_calidad            # últimos 7 días
    python -m poetry run python -m scripts.informe_calidad --dias 30
    python -m poetry run python -m scripts.informe_calidad --json     # para pegar en un informe

**Lee métricas, no datos de negocio**: los ejemplos de respuesta se recortan a 200 caracteres y se
limitan a unos pocos; el resto del informe son contadores y tiempos.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from app.config import get_settings
from app.core.calidad import analizar_respuestas, formatear_informe
from app.core.consola import preparar_consola
from app.db import auditoria_repo, conversacion_repo, feedback_repo
from app.db.pg import pg_disponible, sesion_de_pg

#: Cuántas respuestas se analizan buscando «no sé» y fugas (las más recientes).
MAX_RESPUESTAS = 300


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(description="Informe de calidad del asistente.")
    parser.add_argument("--dias", type=int, default=7, help="Periodo a analizar (por defecto, 7)")
    parser.add_argument("--json", action="store_true", help="Salida JSON en lugar de texto")
    parser.add_argument(
        "--respuestas", type=int, default=MAX_RESPUESTAS, help="Respuestas a analizar"
    )
    return parser.parse_args(argv)


def _milisegundos(valor: float) -> str:
    """Latencia legible (ms o s)."""
    return f"{valor / 1000:.1f} s" if valor >= 1000 else f"{valor:.0f} ms"


def _tabla_por_tool(filas: Sequence[Mapping[str, Any]]) -> list[str]:
    """Una línea por tool con lo que se mira de un vistazo."""
    lineas = [
        f"{'tool':<32}{'llamadas':>9}{'errores':>8}{'p50':>9}{'p95':>9}{'max':>9}{'filas':>8}"
    ]
    for fila in filas:
        errores = int(fila["errores"])
        marca = " !" if errores else ""
        lineas.append(
            f"{fila['tool']!s:<32}{int(fila['llamadas']):>9}{errores:>8}"
            f"{_milisegundos(float(fila['ms_p50'])):>9}{_milisegundos(float(fila['ms_p95'])):>9}"
            f"{_milisegundos(float(fila['ms_max'])):>9}{int(fila['filas']):>8}{marca}"
        )
    return lineas


def _resumen_economico(turnos: Mapping[str, int], mensajes: Mapping[str, int]) -> list[str]:
    """Turnos, ejecuciones y tokens del periodo."""
    preguntas = mensajes.get("preguntas", 0)
    ejecuciones = turnos.get("ejecuciones", 0)
    prompt = mensajes.get("tokens_prompt", 0)
    completion = mensajes.get("tokens_completion", 0)
    por_turno = f"~{prompt / preguntas:,.0f}" if preguntas else "-"
    por_pregunta = f"{ejecuciones / preguntas:.2f}" if preguntas else "-"
    return [
        f"preguntas (turnos):            {turnos.get('turnos', 0)}",
        f"ejecuciones de tool:           {ejecuciones}",
        f"ejecuciones fallidas:          {turnos.get('errores', 0)}",
        f"mensajes guardados:            {mensajes.get('mensajes', 0)}"
        f" ({preguntas} preguntas / {mensajes.get('respuestas', 0)} respuestas)",
        f"tokens de prompt:              {prompt:,} ({por_turno} por pregunta)",
        f"tokens de completion:          {completion:,}",
        f"ejecuciones por pregunta:      {por_pregunta}",
    ]


async def run(argv: Sequence[str] | None = None) -> int:
    """Construye el informe y devuelve el código de salida."""
    preparar_consola()
    args = parse_args(argv)
    settings = get_settings()

    if not await pg_disponible():
        print(
            "PostgreSQL no responde: levanta el stack con 'docker compose up -d postgres qdrant'."
        )
        return 1

    desde = datetime.now(UTC) - timedelta(days=max(1, int(args.dias)))
    async with sesion_de_pg(settings) as sesion:
        por_tool = await auditoria_repo.resumen_por_tool(sesion, desde=desde)
        turnos = await auditoria_repo.resumen_de_turnos(sesion, desde=desde)
        mensajes = await conversacion_repo.resumen_de_mensajes(sesion, desde=desde)
        opiniones = await feedback_repo.resumen_de_feedback(sesion, desde=desde)
        respuestas = await conversacion_repo.ultimas_respuestas(
            sesion, desde=desde, limite=int(args.respuestas)
        )

    analisis = analizar_respuestas(respuestas)
    datos: Mapping[str, Any] = {
        "periodo": {"desde": desde.isoformat(), "dias": int(args.dias)},
        "turnos": turnos,
        "mensajes": mensajes,
        "por_tool": por_tool,
        "respuestas": analisis.como_dict(),
        "feedback": opiniones,
    }

    if args.json:
        print(json.dumps(datos, indent=2, ensure_ascii=False, default=str))
        return 0

    print(formatear_informe(construir_secciones(datos, dias=int(args.dias))))
    if analisis.posibles_fugas:
        print(
            "\n[aviso] Hay respuestas con nombres internos o SQL: revisa los ejemplos y el "
            "request_id en auditoria_tool."
        )
    return 0


def construir_secciones(datos: Mapping[str, Any], *, dias: int) -> dict[str, list[str]]:
    """Secciones del informe de texto a partir de los datos agregados.

    Se separa de `run` para poder comprobar el informe (contenido y que sea ASCII, para la consola
    de Windows) sin abrir PostgreSQL: `tests/unit/test_core_calidad.py` lo ejecuta con datos
    sintéticos.
    """
    turnos: Mapping[str, int] = datos.get("turnos") or {}
    mensajes: Mapping[str, int] = datos.get("mensajes") or {}
    por_tool: Sequence[Mapping[str, Any]] = datos.get("por_tool") or []
    respuestas: Mapping[str, Any] = datos.get("respuestas") or {}
    opiniones: Mapping[str, Any] = datos.get("feedback") or {}
    desde = str((datos.get("periodo") or {}).get("desde", ""))[:16].replace("T", " ")
    sin_respuesta = int(respuestas.get("sin_respuesta") or 0)
    total = int(respuestas.get("respuestas") or 0)
    tasa = float(respuestas.get("tasa_sin_respuesta") or 0.0)

    def ejemplos(clave: str) -> list[str]:
        lista = respuestas.get(clave) or []
        return [f"- {elemento}" for elemento in lista] or ["(ninguno)"]

    return {
        "Periodo": [f"ultimos {dias} dia(s), desde {desde} (UTC)"],
        "Volumen y coste": _resumen_economico(turnos, mensajes),
        "Rendimiento por tool": _tabla_por_tool(por_tool),
        "Calidad de las respuestas": [
            f"respuestas analizadas:           {total}",
            f"terminaron en 'no lo encuentro': {sin_respuesta} ({tasa:.1%})",
            f"con posibles fugas internas:     {int(respuestas.get('posibles_fugas') or 0)}",
        ],
        "Ejemplos de 'no lo encuentro'": ejemplos("ejemplos_sin_respuesta"),
        "Feedback de los usuarios": _resumen_de_feedback(
            opiniones, respuestas_del_bot=int(mensajes.get("respuestas") or 0)
        ),
        "Comentarios de los usuarios": _comentarios(opiniones),
        "Ejemplos de posible fuga (revisar)": ejemplos("ejemplos_de_fuga"),
    }


def _resumen_de_feedback(opiniones: Mapping[str, Any], *, respuestas_del_bot: int) -> list[str]:
    """Feedback del piloto: cuántas respuestas se valoraron y con qué resultado (T8.2).

    La **satisfacción** se calcula solo con las valoraciones que traen opinión (útil o no útil): un
    «neutral» no es ni acierto ni fallo, y contarlo como acierto inflaría la métrica.
    """
    total = int(opiniones.get("total") or 0)
    utiles = int(opiniones.get("utiles") or 0)
    no_utiles = int(opiniones.get("no_utiles") or 0)
    neutrales = int(opiniones.get("neutrales") or 0)
    con_opinion = utiles + no_utiles
    satisfaccion = (utiles / con_opinion) if con_opinion else 0.0
    valoradas = (total / respuestas_del_bot) if respuestas_del_bot else 0.0

    def proporcion(valor: float) -> str:
        return f"{valor:.1%}" if valor else "n/d"

    return [
        f"respuestas valoradas:          {total} de {respuestas_del_bot} ({proporcion(valoradas)})",
        f"reparto:                       utiles={utiles} no_utiles={no_utiles} neutros={neutrales}",
        f"satisfaccion (utiles/totales): {proporcion(satisfaccion)}",
        f"usuarios que valoraron:        {int(opiniones.get('usuarios') or 0)}",
    ]


def _comentarios(opiniones: Mapping[str, Any]) -> list[str]:
    """Últimos comentarios escritos por los usuarios (los que traen texto)."""
    filas = opiniones.get("comentarios") or []
    salida: list[str] = []
    for fila in filas:
        signo = "+" if int(fila.get("rating") or 0) > 0 else "-"
        salida.append(f"- [{signo}] {fila.get('username')}: {fila.get('comentario')}")
    return salida or ["(ninguno)"]


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada del módulo."""
    return asyncio.run(run(argv))


if __name__ == "__main__":  # pragma: no cover - uso manual
    raise SystemExit(main())
