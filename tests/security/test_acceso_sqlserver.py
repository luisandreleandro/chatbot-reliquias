"""Pruebas de seguridad contra SQL Server real (T2.1/T2.2).

Comprueban el flujo completo: JWT → puerta `cUsaChatbot` → alcance de formularios.
Requieren `DATABASE_CHK_URL` y se saltan si el modo desarrollo (`AUTH_DISABLED`) está activo.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.catalog import service
from app.config import get_settings
from app.core.errors import FormularioNoHabilitado, SinAccesoAlBot
from app.db.formitem_repo import contar_registros, listar_registros, obtener_registro
from app.db.mssql import run_query
from app.main import app
from app.security.gate import load_user_context
from scripts.make_token import crear_token

pytestmark = [pytest.mark.security, pytest.mark.integration]

# Tipos «amplios» (`T`,`Q`,`CON`,`TIC`,`SUP`): ven todo el formulario.
USUARIO_HABILITADO = "mleandro@hypergis.pe"
USUARIO_HABILITADO_2 = "mochoa@agmr.ca"
# Tipos restringidos (`COM`): solo su área/creador + workflow. Ver `docs/UFN_FORMITEM.sql`.
USUARIO_RESTRINGIDO = "RUBEN.ROJO@MACONED.COM"
USUARIO_OTRA_EMPRESA = "vzuniga@hypersystemsac.com"
USUARIO_SIN_FLAG = "aarenas@agmr.ca"
USUARIO_INEXISTENTE = "no.existe@dominio.pe"

FORMULARIO_COMUN = 1092
FORMULARIO_SOLO_OTRA_EMPRESA = 1127

# El detalle de un registro nunca debe salirse del conjunto que permite la cabecera.
DETALLE_FUERA_DE_ALCANCE = """
SELECT COUNT(*) AS n FROM (
    SELECT DISTINCT CodItem FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
) D
WHERE D.CodItem NOT IN (SELECT CodItem FROM dbo.UFN_FORMITEM(:cod_form, :username))
"""

CORRELATIVOS_VISIBLES = """
SELECT COUNT(*) AS n FROM dbo.UFN_FORMITEM(:cod_form, :username)
"""


@pytest.fixture(scope="module")
def cliente() -> Iterator[TestClient]:
    """Cliente HTTP con la aplicación real (usa `.env` y la base de datos)."""
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _requiere_jwt_real() -> None:
    if get_settings().auth_disabled:
        pytest.skip("AUTH_DISABLED está activo: las pruebas de JWT no aplican")


def _cabecera(username: str) -> dict[str, str]:
    token = crear_token(username, nombre="Prueba", empresa=1, minutos=5, es_aprobador=False)
    return {"Authorization": f"Bearer {token}"}


def _alcance(username: str, engine: Engine) -> set[int]:
    """Códigos de formulario que el usuario tiene habilitados para el bot."""
    return {f.cod_form for f in load_user_context(username, engine=engine).formularios}


def _formularios_de_me(cliente: TestClient, username: str) -> set[int]:
    """Formularios que la API le devuelve a ese usuario en `GET /v1/me`."""
    respuesta = cliente.get("/v1/me", headers=_cabecera(username))
    return {int(f["cod_form"]) for f in respuesta.json()["formularios"]}


@pytest.fixture(scope="module")
def segundo_usuario(sqlserver: Engine) -> str:
    """Segundo usuario habilitado (creado el 2026-09-29); se salta si no existe.

    Comprueba su alcance de verdad: si no tuviera `cUsaChatbot='1'` en ningún formulario,
    `load_user_context` lanzaría `SinAccesoAlBot` y las comparaciones se saltarían.
    """
    try:
        load_user_context(USUARIO_HABILITADO_2, engine=sqlserver)
    except SinAccesoAlBot:
        pytest.skip(f"{USUARIO_HABILITADO_2} no tiene cUsaChatbot='1' en ningún formulario")
    return USUARIO_HABILITADO_2


def _habilitado(usuario: str, engine: Engine) -> str:
    """Devuelve el usuario si tiene el bot habilitado; si no, salta la prueba."""
    try:
        load_user_context(usuario, engine=engine)
    except SinAccesoAlBot:
        pytest.skip(f"{usuario} no tiene cUsaChatbot='1' en ningún formulario")
    return usuario


@pytest.fixture(scope="module")
def usuario_restringido(sqlserver: Engine) -> str:
    """Usuario de tipo restringido (`COM`): ve solo una parte del formulario."""
    return _habilitado(USUARIO_RESTRINGIDO, sqlserver)


@pytest.fixture(scope="module")
def usuario_otra_empresa(sqlserver: Engine) -> str:
    """Usuario de otra empresa (`COM`, empresa 8) con un formulario distinto."""
    return _habilitado(USUARIO_OTRA_EMPRESA, sqlserver)


class TestPuertaDeAcceso:
    """Solo los usuarios con `cUsaChatbot='1'` entran (D12)."""

    def test_usuario_habilitado_entra(self, cliente: TestClient, sqlserver: Engine) -> None:
        respuesta = cliente.get("/v1/me", headers=_cabecera(USUARIO_HABILITADO))

        assert respuesta.status_code == 200
        cuerpo = respuesta.json()
        assert cuerpo["username"] == USUARIO_HABILITADO
        assert {f["cod_form"] for f in cuerpo["formularios"]} == {1092, 1121}

    def test_usuario_sin_flag_recibe_403(self, cliente: TestClient, sqlserver: Engine) -> None:
        respuesta = cliente.get("/v1/me", headers=_cabecera(USUARIO_SIN_FLAG))

        assert respuesta.status_code == 403
        assert respuesta.json()["error"]["code"] == "SIN_ACCESO"

    def test_usuario_inexistente_recibe_403(self, cliente: TestClient, sqlserver: Engine) -> None:
        respuesta = cliente.get("/v1/me", headers=_cabecera(USUARIO_INEXISTENTE))

        assert respuesta.status_code == 403

    def test_el_403_no_revela_si_el_usuario_existe(
        self, cliente: TestClient, sqlserver: Engine
    ) -> None:
        con_flag = cliente.get("/v1/me", headers=_cabecera(USUARIO_SIN_FLAG)).json()
        inexistente = cliente.get("/v1/me", headers=_cabecera(USUARIO_INEXISTENTE)).json()

        assert con_flag == inexistente

    def test_load_user_context_del_usuario_de_prueba(self, sqlserver: Engine) -> None:
        contexto = load_user_context(USUARIO_HABILITADO, engine=sqlserver)

        assert contexto.puede_consultar(1092) is True
        assert contexto.puede_consultar(1121) is True

    def test_formulario_no_habilitado(self, sqlserver: Engine) -> None:
        contexto = load_user_context(USUARIO_HABILITADO, engine=sqlserver)

        with pytest.raises(FormularioNoHabilitado):
            contexto.exigir_acceso(9999)

    def test_usuario_sin_flag_no_tiene_contexto(self, sqlserver: Engine) -> None:
        with pytest.raises(SinAccesoAlBot):
            load_user_context(USUARIO_SIN_FLAG, engine=sqlserver)


class TestAlcanceDeFormularios:
    """Cada usuario solo ve los formularios que tiene habilitados."""

    def test_campos_del_formulario_habilitado(self, cliente: TestClient, sqlserver: Engine) -> None:
        respuesta = cliente.get(
            "/v1/formularios/1092/campos", headers=_cabecera(USUARIO_HABILITADO)
        )

        assert respuesta.status_code == 200
        cuerpo = respuesta.json()
        assert cuerpo["total"] == 34
        con_lista = [c for c in cuerpo["campos"] if c["tiene_lista"]]
        assert con_lista, "el 1092 debe tener campos con lista de selección"

        tipo_comprobante = next(
            c for c in cuerpo["campos"] if c["nombre_campo"] == "TIPODECOMPROBANTE"
        )
        mostrados = {v["codigo"]: v["mostrado"] for v in tipo_comprobante["valores_lista"]}
        assert mostrados["R1"] == "RECIBO POR HONORARIOS"

    def test_formulario_ajeno_da_403(self, cliente: TestClient, sqlserver: Engine) -> None:
        respuesta = cliente.get(
            "/v1/formularios/9999/campos", headers=_cabecera(USUARIO_HABILITADO)
        )

        assert respuesta.status_code == 403
        assert respuesta.json()["error"]["code"] == "FORMULARIO_NO_HABILITADO"

    def test_formulario_ajeno_da_403_tambien_al_usuario_habilitado(
        self, cliente: TestClient, sqlserver: Engine
    ) -> None:
        """El 1116 existe y otro usuario sí lo tiene, pero no este."""
        respuesta = cliente.get(
            "/v1/formularios/1116/campos", headers=_cabecera(USUARIO_HABILITADO)
        )

        assert respuesta.status_code == 403


class TestComparacionEntreDosUsuarios:
    """T2.6: el alcance lo determina el servidor a partir del usuario del JWT.

    ⚠️ **Actualizado el 2026-09-29 con las funciones nuevas (D36).** Con el script anterior,
    `UFN_FORMITEM` solo exigía `cUsaChatbot='1'` y **no** filtraba por registro. Con el vigente,
    el alcance depende del **tipo de usuario**:

    - Tipos «amplios» (`T`, `Q`, `CON`, `TIC`, `SUP`, y administradores del formulario): ven
      **todos** los registros del formulario.
    - Tipos restringidos (`C`, `A`, `Q`, `CON`, `COM`, `ADM`): solo los de **su área** creados
      **por ellos** (salvo administradores), **más** los del workflow en los que participan.

    Por eso `mleandro@hypergis.pe` (SUP) y `mochoa@agmr.ca` (TIC) coinciden, mientras que los
    usuarios `COM` ven un subconjunto: esa parte se prueba en `TestAlcancePorRegistro`.
    """

    def test_los_dos_usuarios_comparten_los_formularios_base(
        self, segundo_usuario: str, sqlserver: Engine
    ) -> None:
        comun = _alcance(USUARIO_HABILITADO, sqlserver) & _alcance(segundo_usuario, sqlserver)

        assert {1092, 1121} <= comun

    def test_el_segundo_usuario_ve_un_formulario_de_mas(
        self, segundo_usuario: str, sqlserver: Engine
    ) -> None:
        """El alcance no es global: hay formularios habilitados solo para un usuario."""
        extra = _alcance(segundo_usuario, sqlserver) - _alcance(USUARIO_HABILITADO, sqlserver)

        assert extra, "los dos usuarios ven exactamente los mismos formularios"

    def test_el_formulario_exclusivo_se_rechaza_al_que_no_lo_tiene(
        self, cliente: TestClient, segundo_usuario: str, sqlserver: Engine
    ) -> None:
        """200 para quien lo tiene y 403 para quien no, con el mismo endpoint."""
        extra = _alcance(segundo_usuario, sqlserver) - _alcance(USUARIO_HABILITADO, sqlserver)
        exclusivo = min(extra)

        del_dueño = cliente.get(
            f"/v1/formularios/{exclusivo}/campos", headers=_cabecera(segundo_usuario)
        )
        del_otro = cliente.get(
            f"/v1/formularios/{exclusivo}/campos", headers=_cabecera(USUARIO_HABILITADO)
        )

        assert del_dueño.status_code == 200
        assert del_otro.status_code == 403
        assert del_otro.json()["error"]["code"] == "FORMULARIO_NO_HABILITADO"

    def test_dos_usuarios_de_tipo_amplio_ven_lo_mismo(
        self, segundo_usuario: str, sqlserver: Engine
    ) -> None:
        """`SUP` y `TIC` no están restringidos por área ni por creador.

        Los tipos restringidos (`COM`) sí ven menos: ver `TestAlcancePorRegistro`.
        """
        uno = contar_registros(FORMULARIO_COMUN, USUARIO_HABILITADO)
        otro = contar_registros(FORMULARIO_COMUN, segundo_usuario)

        assert uno.total > 0
        assert (uno.total, uno.anulados, uno.finalizados) == (
            otro.total,
            otro.anulados,
            otro.finalizados,
        )

    def test_la_funcion_no_devuelve_filas_a_quien_no_tiene_el_flag(self, sqlserver: Engine) -> None:
        """Segunda capa de seguridad: `aarenas` está activo y con formularios, pero sin
        `cUsaChatbot`, y la propia función devuelve 0 filas (no solo la puerta de la API).
        """
        assert contar_registros(FORMULARIO_COMUN, USUARIO_SIN_FLAG).total == 0
        assert contar_registros(FORMULARIO_COMUN, USUARIO_INEXISTENTE).total == 0

    def test_el_alcance_por_formulario_no_cambia_entre_peticiones(
        self, cliente: TestClient, segundo_usuario: str
    ) -> None:
        """El alcance no depende del cuerpo ni de cabeceras: dos llamadas coinciden."""
        primera = cliente.get("/v1/me", headers=_cabecera(segundo_usuario)).json()
        segunda = cliente.get("/v1/me", headers=_cabecera(segundo_usuario)).json()

        assert primera["formularios"] == segunda["formularios"]

    def test_me_del_segundo_usuario_no_incluye_lo_del_primero_de_mas(
        self, cliente: TestClient, segundo_usuario: str
    ) -> None:
        de_uno = _formularios_de_me(cliente, USUARIO_HABILITADO)
        de_otro = _formularios_de_me(cliente, segundo_usuario)

        assert de_uno != de_otro


class TestAlcancePorRegistro:
    """El aislamiento **por registro** dentro de un mismo formulario (D36).

    Es la verificación que no se pudo hacer con el script anterior: dos usuarios con el 1092
    habilitado ven conjuntos **distintos** de registros, y el que ve menos nunca ve nada que
    el otro no vea.
    """

    def test_el_usuario_restringido_ve_menos_registros(
        self, usuario_restringido: str, sqlserver: Engine
    ) -> None:
        restringido = contar_registros(FORMULARIO_COMUN, usuario_restringido)
        amplio = contar_registros(FORMULARIO_COMUN, USUARIO_HABILITADO)

        assert restringido.total > 0, "el usuario COM debería ver al menos sus propios registros"
        assert restringido.total < amplio.total, (
            f"el tipo COM debería ver menos que un SUP ({restringido.total} vs {amplio.total})"
        )

    def test_el_restringido_solo_ve_un_subconjunto_de_lo_que_ve_el_amplio(
        self, usuario_restringido: str, sqlserver: Engine
    ) -> None:
        """Propiedad clave: el filtro **recorta**, nunca añade registros."""
        del_restringido = {
            r.correlativo
            for r in listar_registros(FORMULARIO_COMUN, usuario_restringido, limite=1000)
        }
        del_amplio = {
            r.correlativo
            for r in listar_registros(FORMULARIO_COMUN, USUARIO_HABILITADO, limite=1000)
        }

        assert del_restringido
        assert del_restringido <= del_amplio, del_restringido - del_amplio

    def test_un_registro_invisible_para_el_restringido_existe_para_el_amplio(
        self, usuario_restringido: str, sqlserver: Engine
    ) -> None:
        """Un correlativo fuera del alcance se comporta como inexistente, no como error."""
        del_restringido = {
            r.correlativo
            for r in listar_registros(FORMULARIO_COMUN, usuario_restringido, limite=1000)
        }
        invisible = next(
            r.correlativo
            for r in listar_registros(FORMULARIO_COMUN, USUARIO_HABILITADO, limite=1000)
            if r.correlativo not in del_restringido
        )

        como_restringido = obtener_registro(
            FORMULARIO_COMUN, username=usuario_restringido, correlativo=invisible
        )
        como_amplio = obtener_registro(
            FORMULARIO_COMUN, username=USUARIO_HABILITADO, correlativo=invisible
        )

        # La cabecera del registro no aparece para el usuario restringido…
        assert como_restringido is None
        # …pero sí para el usuario amplio: el registro existe, simplemente no es suyo.
        assert como_amplio is not None

    def test_el_detalle_no_amplia_el_alcance_de_la_cabecera(
        self, usuario_restringido: str, sqlserver: Engine
    ) -> None:
        """`UFN_FORMITEM_DETALLE` delega en `UFN_FORMITEM`: mismo conjunto de `CodItem`."""
        for usuario in (usuario_restringido, USUARIO_HABILITADO):
            fuera = run_query(
                DETALLE_FUERA_DE_ALCANCE,
                {"cod_form": FORMULARIO_COMUN, "username": usuario},
                engine=sqlserver,
            )

            assert int(fuera[0]["n"]) == 0, usuario

    def test_el_restringido_si_ve_sus_propios_registros(
        self, usuario_restringido: str, sqlserver: Engine
    ) -> None:
        """El recorte no debe dejar al usuario sin acceso a sus propios datos."""
        filas = run_query(
            CORRELATIVOS_VISIBLES,
            {"cod_form": FORMULARIO_COMUN, "username": usuario_restringido},
            engine=sqlserver,
        )

        assert int(filas[0]["n"]) > 0

    def test_el_usuario_de_otra_empresa_solo_tiene_su_formulario(
        self, cliente: TestClient, usuario_otra_empresa: str
    ) -> None:
        formas = _formularios_de_me(cliente, usuario_otra_empresa)

        assert formas, "debería tener al menos un formulario habilitado"
        assert FORMULARIO_COMUN not in formas
        assert FORMULARIO_SOLO_OTRA_EMPRESA in formas

    def test_el_usuario_de_otra_empresa_recibe_403_en_formularios_ajenos(
        self, cliente: TestClient, usuario_otra_empresa: str
    ) -> None:
        for ajeno in (FORMULARIO_COMUN, 1121, 1116):
            respuesta = cliente.get(
                f"/v1/formularios/{ajeno}/campos", headers=_cabecera(usuario_otra_empresa)
            )

            assert respuesta.status_code == 403, ajeno
            assert respuesta.json()["error"]["code"] == "FORMULARIO_NO_HABILITADO"

    def test_la_funcion_no_devuelve_registros_de_otro_formulario(
        self, usuario_otra_empresa: str, sqlserver: Engine
    ) -> None:
        """Pedir un formulario que no tiene habilitado devuelve 0 filas, no las de otro."""
        assert contar_registros(FORMULARIO_COMUN, usuario_otra_empresa).total == 0
        assert contar_registros(FORMULARIO_SOLO_OTRA_EMPRESA, usuario_otra_empresa).total > 0


class TestCatalogoSegunAlcance:
    """El catálogo de campos también queda acotado al alcance del usuario (D36).

    `CAMPOS_DEL_FORMULARIO` se deriva de `UFN_FORMITEM_DETALLE`, así que un usuario que ve
    menos registros puede ver **menos campos**: solo los que aparecen en los suyos. Verificado:
    el 1092 tiene 34 campos para un `SUP`, **33** para un `COM` (le falta
    `ADJUNTARGUADEREMISINSELLADAPO2`, que ninguno de sus 23 registros usa) y **0** para quien
    no tiene el flag (el detalle devuelve vacío).
    """

    def test_el_catalogo_del_restringido_es_un_subconjunto(
        self, usuario_restringido: str, sqlserver: Engine
    ) -> None:
        del_amplio = {
            c.nombre_campo
            for c in service.campos_de_formulario(FORMULARIO_COMUN, USUARIO_HABILITADO)
        }
        del_restringido = {
            c.nombre_campo
            for c in service.campos_de_formulario(FORMULARIO_COMUN, usuario_restringido)
        }

        assert del_restringido
        assert del_restringido <= del_amplio

    def test_la_cache_del_catalogo_no_mezcla_usuarios(
        self, usuario_restringido: str, sqlserver: Engine
    ) -> None:
        """La clave de caché incluye el usuario; si no, se serviría el catálogo de otro."""
        service.limpiar_cache()
        primero = service.campos_de_formulario(FORMULARIO_COMUN, USUARIO_HABILITADO)
        segundo = service.campos_de_formulario(FORMULARIO_COMUN, usuario_restringido)

        assert len(primero) > len(segundo), (
            f"el catálogo del COM ({len(segundo)}) debería ser menor que el del SUP "
            f"({len(primero)}); si son iguales, puede que la caché los esté mezclando"
        )

    def test_el_catalogo_no_expone_campos_de_un_formulario_sin_registros(
        self, usuario_otra_empresa: str, sqlserver: Engine
    ) -> None:
        """Un usuario sin registros en un formulario no obtiene su lista de campos."""
        ajenos = service.campos_de_formulario(FORMULARIO_COMUN, usuario_otra_empresa)

        assert ajenos == []

    def test_el_catalogo_del_formulario_ajeno_si_funciona_para_su_dueño(
        self, usuario_otra_empresa: str, sqlserver: Engine
    ) -> None:
        service.limpiar_cache()

        assert service.campos_de_formulario(FORMULARIO_SOLO_OTRA_EMPRESA, usuario_otra_empresa)

    def test_el_catalogo_de_quien_no_tiene_el_flag_esta_vacio(self, sqlserver: Engine) -> None:
        """`aarenas` está activo y con formularios, pero sin `cUsaChatbot`: catálogo vacío.

        Es el caso que el agente debe saber explicar: «no tienes registros accesibles en este
        formulario», nunca «el formulario no tiene campos».
        """
        service.limpiar_cache()

        assert service.campos_de_formulario(FORMULARIO_COMUN, USUARIO_SIN_FLAG) == []


class TestCacheDelAlcance:
    """El alcance se puede cachear, pero nunca sirve datos de otro usuario."""

    def test_la_cache_esta_indexada_por_usuario(self, sqlserver: Engine) -> None:
        service.limpiar_cache()
        primero = service.formularios_habilitados_cache(USUARIO_HABILITADO, engine=sqlserver)
        segundo = service.formularios_habilitados_cache(USUARIO_SIN_FLAG, engine=sqlserver)

        assert {f.cod_form for f in primero} == {1092, 1121}
        assert segundo == []

    def test_el_alcance_de_dos_usuarios_no_se_mezcla(self, sqlserver: Engine) -> None:
        service.limpiar_cache()
        service.formularios_habilitados_cache(USUARIO_HABILITADO, engine=sqlserver)
        contexto = load_user_context(USUARIO_HABILITADO, engine=sqlserver)

        assert all(f.cod_form in {1092, 1121} for f in contexto.formularios)
