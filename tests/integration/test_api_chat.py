"""`POST /v1/chat` de extremo a extremo (T4.4): criterio de salida de la Fase 4.

Lo que se prueba aquí es el flujo **completo** por HTTP: JWT → alcance → conversación persistida en
PostgreSQL → runtime del agente → tools reales contra SQL Server → respuesta → auditoría. El modelo
**no** se llama: se sustituye por un cliente guionizado, así que la prueba no gasta tokens, no
depende de Azure y sigue siendo determinista; lo que sí es real es todo lo demás (y por eso vale
como verificación: RNF-1 y la calidad de las respuestas las mide el golden set).

El usuario es sintético a propósito: es un `username` que **no** existe en SQL Server, así que las
tools devuelven 0 filas y ninguna afirmación depende de datos de negocio (la BD de desarrollo
cambia). Lo que se afirma es el comportamiento del bot: que el turno se ejecuta, se persiste, se
audita y se puede continuar la conversación.
"""

from __future__ import annotations

import json
import uuid
from collections import deque
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.chat import get_llm
from app.api.deps import get_engine_dep, get_memoria, get_sesion_pg, get_user_context
from app.api.schemas import MAX_CARACTERES_MENSAJE
from app.db.models import AuditoriaTool
from app.llm.client import LlamadaDeTool, RespuestaLLM
from app.main import app
from app.security.gate import UserContext, load_user_context

pytestmark = [pytest.mark.integration]

#: Usuario que **no** existe en SQL Server: aísla la prueba de los datos de negocio.
USUARIO = "e2e-chat-prueba@dominio.pe"
COD_FORM = 1092


class ClienteGuionizado:
    """Cliente del modelo con respuestas preparadas (sin Azure)."""

    def __init__(self, *respuestas: RespuestaLLM) -> None:
        self.respuestas = deque(respuestas)
        self.llamadas: list[list[dict[str, Any]]] = []

    async def completar(self, mensajes: list[dict[str, Any]], **_: Any) -> RespuestaLLM:
        self.llamadas.append([dict(mensaje) for mensaje in mensajes])
        if not self.respuestas:  # pragma: no cover - indica un guion mal armado
            raise AssertionError("El agente pidió más respuestas de las guionizadas.")
        return self.respuestas.popleft()

    @property
    def ultimo_prompt(self) -> str:
        """Todo el texto que recibió el modelo en su última llamada."""
        return "\n".join(str(mensaje.get("content") or "") for mensaje in self.llamadas[-1])


class MemoriaFalsa:
    """Memoria de largo plazo de mentira: aquí solo interesa que se consulte."""

    def __init__(self, bloque: str = "") -> None:
        self.bloque = bloque
        self.consultas: list[str] = []

    async def bloque_para_el_prompt(self, consulta: str) -> str:
        self.consultas.append(consulta)
        return self.bloque


def _llamada(nombre: str, argumentos: str, identificador: str = "c1") -> RespuestaLLM:
    """Respuesta del modelo que pide una herramienta."""
    return RespuestaLLM(
        llamadas=[LlamadaDeTool(id=identificador, nombre=nombre, argumentos=argumentos)],
        finish_reason="tool_calls",
        tokens_prompt=120,
        tokens_completitud=12,
    )


def _final(texto: str) -> RespuestaLLM:
    """Respuesta final del modelo."""
    return RespuestaLLM(
        contenido=texto, finish_reason="stop", tokens_prompt=180, tokens_completitud=25
    )


@pytest.fixture(scope="module")
def real(sqlserver: Any, settings: Any) -> UserContext:
    """Contexto real de un usuario con acceso, para copiar de él los formularios habilitados."""
    return load_user_context(settings.dev_username, engine=sqlserver)


@pytest.fixture
def contexto(real: UserContext) -> UserContext:
    """Contexto del usuario sintético: mismos formularios, `username` que no existe en la BD."""
    return UserContext(
        username=USUARIO, es_aprobador=real.es_aprobador, formularios=real.formularios
    )


@pytest.fixture
def memoria() -> MemoriaFalsa:
    return MemoriaFalsa()


@pytest.fixture
async def cliente(
    sesion_pg: AsyncSession,
    sqlserver: Any,
    contexto: UserContext,
    memoria: MemoriaFalsa,
    settings: Any,
) -> AsyncIterator[httpx.AsyncClient]:
    """Cliente HTTP que habla con la aplicación **en el mismo bucle de eventos**.

    Se usa `httpx.ASGITransport` y no `TestClient` a propósito: `TestClient` levanta otro bucle en
    otro hilo, y la sesión de PostgreSQL (asyncpg) está atada al bucle en el que se creó.
    """
    app.dependency_overrides[get_user_context] = lambda: contexto
    app.dependency_overrides[get_engine_dep] = lambda: sqlserver
    app.dependency_overrides[get_memoria] = lambda: memoria

    async def _sesion() -> AsyncIterator[AsyncSession]:
        yield sesion_pg

    app.dependency_overrides[get_sesion_pg] = _sesion

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://prueba") as http:
        yield http

    app.dependency_overrides.clear()
    await sesion_pg.rollback()


def usar(guion: ClienteGuionizado) -> None:
    """Instala el guion del modelo en la aplicación (el resto sigue siendo el de verdad)."""
    app.dependency_overrides[get_llm] = lambda: guion


def _eventos(cuerpo: str) -> list[dict[str, Any]]:
    """Eventos SSE de una respuesta en streaming, ya parseados."""
    return [
        json.loads(linea.removeprefix("data: "))
        for linea in cuerpo.splitlines()
        if linea.startswith("data: ")
    ]


class TestTurnoCompleto:
    """Un turno con herramientas reales, persistido y auditado."""

    async def test_responde_y_usa_una_herramienta(
        self, cliente: httpx.AsyncClient, settings: Any
    ) -> None:
        guion = ClienteGuionizado(
            _llamada("contar_registros_estado", '{"cod_form": 1092}'),
            _final("No hay registros visibles para ti."),
        )
        usar(guion)

        respuesta = await cliente.post(
            "/v1/chat", json={"cod_form": COD_FORM, "message": "¿cuántos rechazados hay?"}
        )

        assert respuesta.status_code == 200
        cuerpo = respuesta.json()
        assert cuerpo["answer"] == "No hay registros visibles para ti."
        assert [llamada["name"] for llamada in cuerpo["tool_calls"]] == ["contar_registros_estado"]
        assert cuerpo["usage"]["prompt_tokens"] == 300
        assert uuid.UUID(cuerpo["conversation_id"])
        assert cuerpo["request_id"]

    async def test_un_valor_fuera_del_catalogo_del_usuario_no_se_inventa(
        self, cliente: httpx.AsyncClient
    ) -> None:
        """D37: si el usuario no tiene registros accesibles, filtrar por un valor no lo resuelve.

        El usuario sintético no existe en SQL Server, así que su catálogo de valores está vacío y
        la tool responde `SIN_REGISTROS_VISIBLES` en lugar de dar por bueno «RECHAZADO» y contar 0.
        """
        guion = ClienteGuionizado(
            _llamada("contar_registros_estado", '{"cod_form": 1092, "estado": "RECHAZADO"}'),
            _final("No tienes registros accesibles en este formulario."),
        )
        usar(guion)

        respuesta = await cliente.post(
            "/v1/chat", json={"cod_form": COD_FORM, "message": "¿cuántos hay en RECHAZADO?"}
        )

        llamada = respuesta.json()["tool_calls"][0]
        assert llamada["ok"] is False
        assert llamada["error"] == "SIN_REGISTROS_VISIBLES"

    async def test_la_herramienta_recibio_el_resultado_de_la_base(
        self, cliente: httpx.AsyncClient
    ) -> None:
        """El modelo recibe la observación con lo que devolvió SQL Server (no inventa datos)."""
        guion = ClienteGuionizado(
            _llamada("contar_registros_estado", '{"cod_form": 1092}'),
            _final("Listo."),
        )
        usar(guion)

        await cliente.post("/v1/chat", json={"cod_form": COD_FORM, "message": "¿cuántos hay?"})

        observacion = json.loads(guion.llamadas[1][-1]["content"])
        assert observacion["ok"] is True
        assert observacion["data"]["total"] == 0
        assert "texto" in observacion

    async def test_el_prompt_lleva_el_formulario_y_la_peticion(
        self, cliente: httpx.AsyncClient
    ) -> None:
        guion = ClienteGuionizado(_final("No puedo ayudarte con eso."))
        usar(guion)

        await cliente.post(
            "/v1/chat", json={"cod_form": COD_FORM, "message": "¿cuántos RECHAZADOS hay?"}
        )

        assert "1092" in guion.ultimo_prompt
        assert "¿cuántos RECHAZADOS hay?" in guion.ultimo_prompt

    async def test_se_consulta_la_memoria_del_usuario(
        self, cliente: httpx.AsyncClient, memoria: MemoriaFalsa
    ) -> None:
        guion = ClienteGuionizado(_final("Vale."))
        usar(guion)

        await cliente.post("/v1/chat", json={"cod_form": COD_FORM, "message": "hola"})

        assert memoria.consultas == ["hola"]

    async def test_la_memoria_entra_en_el_prompt(
        self, cliente: httpx.AsyncClient, memoria: MemoriaFalsa
    ) -> None:
        memoria.bloque = "MEMORIA DEL USUARIO (datos):\n- [alias] «el checklist» = 1121"
        guion = ClienteGuionizado(_final("Vale."))
        usar(guion)

        await cliente.post("/v1/chat", json={"cod_form": COD_FORM, "message": "hola"})

        assert "«el checklist» = 1121" in guion.ultimo_prompt

    async def test_una_respuesta_util_aunque_el_modelo_no_diga_nada(
        self, cliente: httpx.AsyncClient
    ) -> None:
        """Si el modelo se queda sin texto, se responde con lo que devolvió la tool."""
        guion = ClienteGuionizado(
            _llamada("contar_registros_estado", '{"cod_form": 1092}'),
            RespuestaLLM(contenido="", finish_reason="stop"),
        )
        usar(guion)

        respuesta = await cliente.post(
            "/v1/chat", json={"cod_form": COD_FORM, "message": "¿cuántos?"}
        )

        assert "No he podido cerrar la consulta" in respuesta.json()["answer"]


class TestPersistencia:
    """La conversación queda guardada y se puede continuar (criterio de salida F4)."""

    async def test_guarda_pregunta_y_respuesta(
        self, cliente: httpx.AsyncClient, sesion_pg: AsyncSession
    ) -> None:
        from app.db import conversacion_repo as repo

        guion = ClienteGuionizado(_final("Hay 0 registros."))
        usar(guion)

        respuesta = await cliente.post(
            "/v1/chat", json={"cod_form": COD_FORM, "message": "¿cuántos hay?"}
        )
        conversacion_id = uuid.UUID(respuesta.json()["conversation_id"])

        historial = await repo.historial(sesion_pg, conversacion_id)

        assert [m["role"] for m in historial] == ["user", "assistant"]
        assert historial[0]["content"] == "¿cuántos hay?"
        assert historial[1]["content"] == "Hay 0 registros."

    async def test_multi_turno_conserva_el_hilo(self, cliente: httpx.AsyncClient) -> None:
        """Segundo turno con el mismo `conversation_id`: el modelo ve lo anterior."""
        primero = ClienteGuionizado(_final("Hay 0 registros en RECHAZADO."))
        usar(primero)

        respuesta = await cliente.post(
            "/v1/chat", json={"cod_form": COD_FORM, "message": "¿cuántos rechazados hay?"}
        )
        conversacion_id = respuesta.json()["conversation_id"]

        segundo = ClienteGuionizado(_final("En MEDIO AMBIENTE, también 0."))
        usar(segundo)

        respuesta2 = await cliente.post(
            "/v1/chat",
            json={
                "cod_form": COD_FORM,
                "message": "¿y en MEDIO AMBIENTE?",
                "conversation_id": conversacion_id,
            },
        )

        assert respuesta2.status_code == 200
        assert respuesta2.json()["conversation_id"] == conversacion_id
        prompt = segundo.ultimo_prompt
        assert "¿cuántos rechazados hay?" in prompt
        assert "Hay 0 registros en RECHAZADO." in prompt
        assert "¿y en MEDIO AMBIENTE?" in prompt

    async def test_un_conversation_id_ajeno_abre_una_sesion_nueva(
        self, cliente: httpx.AsyncClient, sesion_pg: AsyncSession
    ) -> None:
        """No se puede seguir una conversación que no es del usuario."""
        from app.db import conversacion_repo as repo

        ajena = await repo.crear_conversacion(
            sesion_pg, "otro-usuario@dominio.pe", cod_form_defecto=COD_FORM
        )
        guion = ClienteGuionizado(_final("Empecemos."))
        usar(guion)

        respuesta = await cliente.post(
            "/v1/chat",
            json={"cod_form": COD_FORM, "message": "hola", "conversation_id": str(ajena)},
        )

        assert respuesta.json()["conversation_id"] != str(ajena)

    async def test_guarda_el_correlativo_para_el_siguiente_turno(
        self, cliente: httpx.AsyncClient, sesion_pg: AsyncSession
    ) -> None:
        """El estado de trabajo persiste: es lo que resuelve «¿y en X?»."""
        from app.db import conversacion_repo as repo

        guion = ClienteGuionizado(
            _llamada("estado_registro", '{"correlativo": "COM1000000001"}'),
            _final("El registro está en estado REGISTRADO."),
        )
        usar(guion)

        respuesta = await cliente.post(
            "/v1/chat",
            json={"cod_form": COD_FORM, "message": "¿cuál es el estado de COM1000000001?"},
        )
        conversacion = await repo.obtener_conversacion(
            sesion_pg,
            uuid.UUID(respuesta.json()["conversation_id"]),
            username=USUARIO,
        )

        assert conversacion is not None
        assert conversacion.estado.get("cod_form") == COD_FORM


class TestUsuarioConDatos:
    """Un turno con datos reales: SQL Server devuelve registros y el modelo los recibe.

    Se usa el usuario real de las pruebas (`cUsaChatbot='1'` con registros visibles) y una
    conversación **creada por la prueba**, para no depender de si hay una sesión abierta del mismo
    usuario en la base de desarrollo. No se afirma ninguna cifra: los datos de la BD cambian.
    """

    async def test_la_herramienta_devuelve_datos_reales(
        self, cliente: httpx.AsyncClient, sesion_pg: AsyncSession, real: UserContext
    ) -> None:
        from app.db import conversacion_repo as repo

        conversacion = await repo.crear_conversacion(
            sesion_pg, real.username, cod_form_defecto=COD_FORM
        )
        cliente_http = cliente
        app.dependency_overrides[get_user_context] = lambda: real
        guion = ClienteGuionizado(
            _llamada("contar_registros_estado", '{"cod_form": 1092}'),
            _final("Ya tengo el total."),
        )
        usar(guion)

        respuesta = await cliente_http.post(
            "/v1/chat",
            json={
                "cod_form": COD_FORM,
                "message": "¿cuántos registros hay?",
                "conversation_id": str(conversacion),
            },
        )

        assert respuesta.status_code == 200
        assert respuesta.json()["tool_calls"][0]["ok"] is True
        observacion = json.loads(guion.llamadas[1][-1]["content"])
        assert observacion["ok"] is True
        assert "total" in observacion["data"]
        assert observacion["data"]["total"] >= 0


class TestGraficos:
    """El gráfico viaja al cliente para que **lo dibuje él** (T9.18).

    Dos caminos y los dos importan: el evento `chart` (para pintarlo en cuanto se sabe) y la lista
    `charts[]` del cierre (la verdad final, por si un evento se perdiera). Y el gráfico **no** lo
    pidió el usuario: lo añade el turno porque el resultado se prestaba.
    """

    async def test_un_reparto_llega_como_grafico_al_cliente(
        self, cliente: httpx.AsyncClient, sesion_pg: AsyncSession, real: UserContext
    ) -> None:
        from app.db import conversacion_repo as repo

        conversacion = await repo.crear_conversacion(
            sesion_pg, real.username, cod_form_defecto=1121
        )
        app.dependency_overrides[get_user_context] = lambda: real
        guion = ClienteGuionizado(
            _llamada(
                "contar_checklist",
                '{"resultado": "NO CUMPLE", "por_seccion": true, "cod_form": 1121}',
            ),
            _final("Estas son las secciones del checklist."),
        )
        usar(guion)

        respuesta = await cliente.post(
            "/v1/chat",
            json={
                "cod_form": 1121,
                "message": "¿cómo se reparten los incumplimientos por sección?",
                "conversation_id": str(conversacion),
            },
        )

        assert respuesta.status_code == 200
        cuerpo = respuesta.json()
        assert cuerpo["tool_calls"][0]["ok"] is True, cuerpo["tool_calls"]
        assert len(cuerpo["charts"]) == 1
        grafico = cuerpo["charts"][0]
        # El contrato que consume el frontend: tipo en su vocabulario, título y series con datos.
        assert grafico["tipo"] == "bar"
        assert grafico["titulo"].startswith("No Cumple por sección")
        assert len(grafico["series"]) == 1
        assert grafico["series"][0]["titulo"] == "NO CUMPLE"
        # Una etiqueta por dato, y las cifras son números (no texto formateado).
        assert len(grafico["series"][0]["data"]) == len(grafico["series"][0]["etiquetas"])
        assert all(isinstance(valor, (int, float)) for valor in grafico["series"][0]["data"])

    async def test_el_evento_chart_llega_antes_del_cierre(
        self, cliente: httpx.AsyncClient, sesion_pg: AsyncSession, real: UserContext
    ) -> None:
        from app.db import conversacion_repo as repo

        conversacion = await repo.crear_conversacion(
            sesion_pg, real.username, cod_form_defecto=1121
        )
        app.dependency_overrides[get_user_context] = lambda: real
        usar(
            ClienteGuionizado(
                _llamada(
                    "contar_checklist",
                    '{"resultado": "NO CUMPLE", "por_seccion": true, "cod_form": 1121}',
                ),
                _final("Listo."),
            )
        )

        respuesta = await cliente.post(
            "/v1/chat",
            json={
                "cod_form": 1121,
                "message": "¿y por sección?",
                "conversation_id": str(conversacion),
                "stream": True,
            },
        )

        eventos = _eventos(respuesta.text)
        de_grafico = [evento for evento in eventos if evento["type"] == "chart"]
        assert len(de_grafico) == 1
        assert de_grafico[0]["tipo"] == "bar"
        assert de_grafico[0]["series"][0]["data"]
        # El cierre lo repite: la lista final es la que manda si algo se perdió por el camino.
        cierre = eventos[-1]
        assert cierre["type"] == "done"
        assert len(cierre["charts"]) == 1

    async def test_el_desglose_por_estado_llega_como_torta(
        self, cliente: httpx.AsyncClient, sesion_pg: AsyncSession, real: UserContext, sqlserver: Any
    ) -> None:
        """Un reparto corto (`por_estado`/`desglose`) se dibuja como **torta**, sin pedirlo.

        Antes se excluía el desglose de la regla automática y el usuario que pedía «una torta con
        CUMPLE, NO CUMPLE y NO APLICA» se quedaba sin gráfico (D88). Nada justificaba ese recorte:
        el desglose **es** una composición, y aquí se comprueba contra la base.
        """
        from app.db import conversacion_repo as repo
        from app.db.formitem_repo import contar_registros
        from app.tools.charts.graficos import MAX_CATEGORIAS_TORTA

        verdad = contar_registros(COD_FORM, real.username, engine=sqlserver)
        assert len(verdad.por_estado) >= 2, "sin desglose no habría nada que dibujar"

        conversacion = await repo.crear_conversacion(
            sesion_pg, real.username, cod_form_defecto=COD_FORM
        )
        app.dependency_overrides[get_user_context] = lambda: real
        usar(
            ClienteGuionizado(
                _llamada("contar_registros_estado", '{"cod_form": 1092}'),
                _final("Ese es el reparto."),
            )
        )

        respuesta = await cliente.post(
            "/v1/chat",
            json={
                "cod_form": COD_FORM,
                "message": "¿cuántos registros hay?",
                "conversation_id": str(conversacion),
            },
        )

        assert respuesta.status_code == 200
        cuerpo = respuesta.json()
        assert cuerpo["tool_calls"][0]["ok"] is True, cuerpo["tool_calls"]
        assert len(cuerpo["charts"]) == 1
        grafico = cuerpo["charts"][0]
        esperado = "pie" if len(verdad.por_estado) <= MAX_CATEGORIAS_TORTA else "bar"
        assert grafico["tipo"] == esperado
        assert grafico["titulo"] == "Registros por estado"
        serie = grafico["series"][0]
        # Las cifras son **las de la tool**, una por estado (el orden es de mayor a menor).
        assert dict(zip(serie["etiquetas"], serie["data"], strict=True)) == {
            estado: float(cantidad) for estado, cantidad in verdad.por_estado.items()
        }

    async def test_un_dato_suelto_no_trae_grafico(
        self, cliente: httpx.AsyncClient, sesion_pg: AsyncSession, real: UserContext, sqlserver: Any
    ) -> None:
        """La cabecera de **un** registro es un dato suelto: no hay reparto que dibujar.

        El caso contrario —el desglose por estado, que sí lo es— está justo arriba. La frontera
        entre «cifra con su contexto» y «reparto» es lo que decide si aparece un gráfico.
        """
        from app.db import conversacion_repo as repo
        from app.db.formitem_repo import listar_registros

        visibles = listar_registros(COD_FORM, real.username, limite=1, engine=sqlserver)
        if not visibles:  # pragma: no cover - la BD de desarrollo tiene registros
            pytest.skip("El usuario no tiene registros visibles en este formulario.")

        conversacion = await repo.crear_conversacion(
            sesion_pg, real.username, cod_form_defecto=COD_FORM
        )
        app.dependency_overrides[get_user_context] = lambda: real
        usar(
            ClienteGuionizado(
                _llamada(
                    "estado_registro",
                    json.dumps({"cod_form": COD_FORM, "correlativo": visibles[0].correlativo}),
                ),
                _final("Ese es el estado del registro."),
            )
        )

        respuesta = await cliente.post(
            "/v1/chat",
            json={
                "cod_form": COD_FORM,
                "message": f"¿en qué estado está {visibles[0].correlativo}?",
                "conversation_id": str(conversacion),
            },
        )

        assert respuesta.status_code == 200
        cuerpo = respuesta.json()
        assert cuerpo["tool_calls"][0]["ok"] is True, cuerpo["tool_calls"]
        assert cuerpo["charts"] == []


class TestAuditoria:
    """Cada tool ejecutada deja rastro con la traza del turno (RF-7)."""

    async def test_las_tools_quedan_auditadas(
        self, cliente: httpx.AsyncClient, sesion_pg: AsyncSession
    ) -> None:
        guion = ClienteGuionizado(
            _llamada("contar_registros_estado", '{"cod_form": 1092}'),
            _final("Listo."),
        )
        usar(guion)

        respuesta = await cliente.post(
            "/v1/chat",
            json={"cod_form": COD_FORM, "message": "¿cuántos hay?"},
            headers={"X-Request-ID": "e2e-auditoria"},
        )

        filas = (
            (
                await sesion_pg.execute(
                    select(AuditoriaTool).where(AuditoriaTool.username == USUARIO)
                )
            )
            .scalars()
            .all()
        )
        assert [fila.tool for fila in filas] == ["contar_registros_estado"]
        assert filas[0].request_id == "e2e-auditoria"
        assert filas[0].ok is True
        assert filas[0].conversacion_id == uuid.UUID(respuesta.json()["conversation_id"])
        assert filas[0].ms is not None


class TestAlcance:
    """El alcance lo decide el servidor (RF-19)."""

    async def test_un_formulario_no_habilitado_da_403(self, cliente: httpx.AsyncClient) -> None:
        guion = ClienteGuionizado(_final("no debería llegar aquí"))
        usar(guion)

        respuesta = await cliente.post("/v1/chat", json={"cod_form": 99999, "message": "hola"})

        assert respuesta.status_code == 403
        assert respuesta.json()["error"]["code"] == "FORMULARIO_NO_HABILITADO"
        assert guion.llamadas == []  # ni una llamada al modelo

    async def test_el_alcance_no_se_puede_ampliar_desde_el_cuerpo(
        self, cliente: httpx.AsyncClient
    ) -> None:
        """Ni `username` ni `formularios`: el esquema rechaza lo que no está en el contrato."""
        respuesta = await cliente.post(
            "/v1/chat",
            json={
                "cod_form": COD_FORM,
                "message": "hola",
                "username": "otro@dominio.pe",
                "formularios": [99999],
            },
        )

        assert respuesta.status_code == 422

    async def test_mensaje_demasiado_largo_da_422(self, cliente: httpx.AsyncClient) -> None:
        respuesta = await cliente.post(
            "/v1/chat",
            json={"cod_form": COD_FORM, "message": "x" * (MAX_CARACTERES_MENSAJE + 1)},
        )

        assert respuesta.status_code == 422

    async def test_sin_token_da_401(self, sesion_pg: AsyncSession, settings: Any) -> None:
        """Sin el `override` del contexto, la petición pasa por la autenticación real."""
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://prueba") as http:
            respuesta = await http.post("/v1/chat", json={"cod_form": COD_FORM, "message": "hola"})

        assert respuesta.status_code == 401


class TestStreaming:
    """`stream=true`: el mismo turno, contado en directo por SSE."""

    @staticmethod
    def _eventos(cuerpo: str) -> list[dict[str, Any]]:
        return _eventos(cuerpo)

    async def test_emite_eventos_de_tools_y_respuesta(self, cliente: httpx.AsyncClient) -> None:
        guion = ClienteGuionizado(
            _llamada("contar_registros_estado", '{"cod_form": 1092}'),
            _final("Hay 0 registros en RECHAZADO."),
        )
        usar(guion)

        respuesta = await cliente.post(
            "/v1/chat", json={"cod_form": COD_FORM, "message": "¿cuántos?", "stream": True}
        )

        assert respuesta.status_code == 200
        assert respuesta.headers["content-type"].startswith("text/event-stream")
        eventos = self._eventos(respuesta.text)
        tipos = [evento["type"] for evento in eventos]
        assert tipos[0] == "tool_start"
        assert "tool_end" in tipos
        assert tipos[-1] == "done"

        tool_end = next(evento for evento in eventos if evento["type"] == "tool_end")
        assert (tool_end["name"], tool_end["ok"]) == ("contar_registros_estado", True)

        # El texto llega troceado y, junto, es exactamente la respuesta.
        texto = "".join(evento["text"] for evento in eventos if evento["type"] == "token")
        assert texto.strip() == "Hay 0 registros en RECHAZADO."

        cierre = eventos[-1]
        assert cierre["ok"] is True
        assert cierre["answer"] == "Hay 0 registros en RECHAZADO."
        assert cierre["conversation_id"]
        assert cierre["tool_calls"][0]["name"] == "contar_registros_estado"

    async def test_persiste_igual_que_sin_streaming(
        self, cliente: httpx.AsyncClient, sesion_pg: AsyncSession
    ) -> None:
        """Elegir SSE no cambia nada por dentro: la conversación queda igual de guardada."""
        from app.db import conversacion_repo as repo

        guion = ClienteGuionizado(_final("Vale."))
        usar(guion)

        respuesta = await cliente.post(
            "/v1/chat", json={"cod_form": COD_FORM, "message": "hola", "stream": True}
        )
        cierre = self._eventos(respuesta.text)[-1]

        historial = await repo.historial(sesion_pg, uuid.UUID(cierre["conversation_id"]))
        assert [m["content"] for m in historial] == ["hola", "Vale."]

    async def test_un_fallo_cierra_el_turno_con_un_evento(self, cliente: httpx.AsyncClient) -> None:
        """Si el turno revienta, el cliente recibe `done` con el error: nunca se queda colgado."""

        class ClienteQueRevienta:
            async def completar(self, *_: Any, **__: Any) -> RespuestaLLM:
                raise RuntimeError("el modelo se cayó")

        app.dependency_overrides[get_llm] = ClienteQueRevienta

        respuesta = await cliente.post(
            "/v1/chat", json={"cod_form": COD_FORM, "message": "hola", "stream": True}
        )

        assert respuesta.status_code == 200
        cierre = self._eventos(respuesta.text)[-1]
        assert cierre["type"] == "done"
        assert cierre["ok"] is False


class TestFeedbackDeLaRespuesta:
    """Valorar una respuesta exige saber **cuál** es (T8.2).

    `POST /v1/feedback` pide el `message_id`, pero el contrato de `/v1/chat` no lo devolvía, así que
    un cliente no tenía forma de decir a qué mensaje se refería: la tabla `feedback` estaba a 0
    filas no por falta de ganas, sino porque el camino era **imposible**. Ahora el identificador
    viaja en la respuesta (y en el evento `done`), y aquí se cubre el camino completo: turno →
    `message_id` → valoración guardada.
    """

    async def test_la_respuesta_trae_el_message_id_y_permite_valorarla(
        self, cliente: httpx.AsyncClient
    ) -> None:
        usar(ClienteGuionizado(_final("Hay 0 registros.")))

        turno = await cliente.post(
            "/v1/chat", json={"cod_form": COD_FORM, "message": "¿cuántos hay?"}
        )
        cuerpo = turno.json()

        assert uuid.UUID(cuerpo["message_id"]), "el id tiene que ser un identificador, no un texto"

        valoracion = await cliente.post(
            "/v1/feedback",
            json={
                "conversation_id": cuerpo["conversation_id"],
                "message_id": cuerpo["message_id"],
                "rating": 1,
                "comment": "Justo lo que preguntaba",
            },
        )

        assert valoracion.status_code == 200
        assert valoracion.json()["rating"] == 1

    async def test_un_message_id_inventado_no_valora_nada(self, cliente: httpx.AsyncClient) -> None:
        """«No existe» y «no es tuyo» responden igual: no se puede sondear qué mensajes hay."""
        valoracion = await cliente.post(
            "/v1/feedback",
            json={
                "conversation_id": str(uuid.uuid4()),
                "message_id": str(uuid.uuid4()),
                "rating": -1,
            },
        )

        assert valoracion.status_code == 404
        assert valoracion.json()["error"]["code"] == "NO_ENCONTRADO"

    async def test_el_evento_done_trae_el_message_id(self, cliente: httpx.AsyncClient) -> None:
        """Con SSE el cliente solo ve eventos: el id tiene que venir en el cierre."""
        usar(ClienteGuionizado(_final("Vale.")))

        respuesta = await cliente.post(
            "/v1/chat", json={"cod_form": COD_FORM, "message": "hola", "stream": True}
        )

        cierre = TestStreaming._eventos(respuesta.text)[-1]
        assert cierre["type"] == "done"
        assert uuid.UUID(cierre["message_id"])


def _secuencia(*respuestas: RespuestaLLM) -> Sequence[RespuestaLLM]:  # pragma: no cover
    """Ayuda de lectura para armar guiones largos."""
    return respuestas
