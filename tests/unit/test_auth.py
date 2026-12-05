"""Pruebas unitarias de `app.core.auth` (T2.3).

La clave aquí es **la compatibilidad con el token real**: .NET firma HMAC-SHA256 con una clave
compartida, pero declara el algoritmo con su nombre XML-DSig
(`http://www.w3.org/2001/04/xmldsig-more#hmac-sha256`). Si eso no se acepta, ningún usuario
real puede autenticarse.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import jwt
import pytest

from app.config import Settings
from app.core.auth import (
    ALGORITMO_DOTNET,
    ALGORITMO_ESTANDAR,
    Claims,
    decode_token,
    extraer_token,
    firmar,
    payload_como_emite_dotnet,
    verificar_firma,
)
from app.core.errors import NoAutenticado

CLAVE = "clave-de-prueba-solo-para-tests"
USUARIO = "mleandro@hypergis.pe"
ISSUER = "https://formufacil.com"
AUDIENCE = "FormufacilCollector"


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "JWT_KEY": CLAVE,
        "JWT_ISSUER": ISSUER,
        "JWT_AUDIENCE": AUDIENCE,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)  # type: ignore[arg-type]


def _b64url(datos: bytes) -> str:
    """Codifica base64url sin relleno, como exige JWT."""
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode("ascii")


def _manual(
    payload: Mapping[str, Any],
    *,
    clave: str = CLAVE,
    algoritmo: str = ALGORITMO_DOTNET,
    firma: str | None = None,
) -> str:
    """Arma un token a mano para poder forzar `alg` o una firma inválida."""
    cabecera = _b64url(json.dumps({"alg": algoritmo, "typ": "JWT"}).encode("utf-8"))
    cuerpo = _b64url(json.dumps(dict(payload)).encode("utf-8"))
    if firma is None:
        firma = _b64url(
            hmac.new(
                clave.encode("utf-8"), f"{cabecera}.{cuerpo}".encode("ascii"), hashlib.sha256
            ).digest()
        )
    return f"{cabecera}.{cuerpo}.{firma}"


def _token(settings: Settings, *, clave: str | None = None, **overrides: object) -> str:
    """Token con el mismo formato que el real, firmado con `firmar`."""
    emisor = _settings(JWT_KEY=clave) if clave is not None else settings
    payload = payload_como_emite_dotnet(
        USUARIO, emisor, nombre="Marlon Leandro", es_aprobador=False
    )
    payload.update(overrides)
    return firmar(payload, emisor)


def _expirado(settings: Settings, minutos: int = 5) -> str:
    """Token ya caducado (epoch en segundos, como .NET)."""
    exp = int((datetime.now(UTC) - timedelta(minutes=minutos)).timestamp())
    return _token(settings, exp=exp)


class TestDecodeToken:
    """Validación de firma, emisor, audiencia y caducidad."""

    def test_token_valido(self) -> None:
        settings = _settings()
        claims = decode_token(_token(settings), settings)

        assert isinstance(claims, Claims)
        assert claims.username == USUARIO
        assert claims.es_aprobador is False
        assert claims.nombre == "Marlon Leandro"
        assert claims.empresa == 1

    def test_aprobador(self) -> None:
        settings = _settings()
        claims = decode_token(_token(settings, isApprover=True), settings)

        assert claims.es_aprobador is True

    def test_admin(self) -> None:
        settings = _settings()
        claims = decode_token(_token(settings, isAdmin=True), settings)

        assert claims.es_admin is True

    def test_sin_el_claim_no_es_admin(self) -> None:
        settings = _settings()

        assert decode_token(_token(settings), settings).es_admin is False

    def test_el_texto_false_no_concede_el_rol(self) -> None:
        """Estricto: `bool("false")` es `True`; un rol no se concede en silencio (D82)."""
        settings = _settings()
        claims = decode_token(_token(settings, isAdmin="false"), settings)

        assert claims.es_admin is False

    def test_acepta_el_claim_sub_como_alternativa(self) -> None:
        settings = _settings()
        claims = decode_token(_token(settings, userid=None, sub="otro@dominio.pe"), settings)

        assert claims.username == "otro@dominio.pe"

    def test_token_caducado(self) -> None:
        settings = _settings()

        with pytest.raises(NoAutenticado, match="caducado"):
            decode_token(_expirado(settings), settings)

    def test_firma_incorrecta(self) -> None:
        settings = _settings()

        with pytest.raises(NoAutenticado, match="firma"):
            decode_token(_token(settings, clave="otra-clave-distinta"), settings)

    def test_emisor_incorrecto(self) -> None:
        settings = _settings()

        with pytest.raises(NoAutenticado):
            decode_token(_token(settings, iss="https://otro-sitio.com"), settings)

    def test_audiencia_incorrecta(self) -> None:
        settings = _settings()

        with pytest.raises(NoAutenticado):
            decode_token(_token(settings, aud="OtraAudiencia"), settings)

    def test_sin_claim_de_usuario(self) -> None:
        settings = _settings()

        with pytest.raises(NoAutenticado, match="userid"):
            decode_token(_token(settings, userid=None), settings)

    def test_usuario_vacio(self) -> None:
        settings = _settings()

        with pytest.raises(NoAutenticado, match="userid"):
            decode_token(_token(settings, userid="   "), settings)

    def test_sin_clave_configurada_en_el_servicio(self) -> None:
        settings = _settings(JWT_KEY="")

        with pytest.raises(NoAutenticado, match="clave JWT"):
            decode_token(_token(_settings()), settings)

    def test_texto_que_no_es_un_token(self) -> None:
        with pytest.raises(NoAutenticado):
            decode_token("no-soy-un-token", _settings())

    def test_el_mensaje_no_expone_la_clave(self) -> None:
        settings = _settings()
        try:
            decode_token(_token(settings, clave="clave-secreta-ajena"), settings)
        except NoAutenticado as exc:
            assert "clave-secreta-ajena" not in str(exc)
        else:  # pragma: no cover
            pytest.fail("se esperaba NoAutenticado")


class TestCompatibilidadConDotNet:
    """El token real lo emite `JwtSecurityTokenHandler`; hay que aceptarlo tal cual.

    Caso verificado con un token de producción el 2026-09-29: sin estos ajustes, **todos**
    los tokens reales devolvían 401 por `InvalidAlgorithmError`.
    """

    # Payload real (estructura y valores), solo la firma es de prueba. El `exp` del token de
    # producción fue `1790716934` (= 2026-09-29 18:22 UTC): se recalcula para que la suite no
    # caduque con el calendario; lo que se valida aquí es la **forma** del payload.
    PAYLOAD_PRODUCCION: ClassVar[dict[str, Any]] = {
        "userid": "mleandro@hypergis.pe",
        "username": "MARLON LEANDRO RAMIREZ",
        "usercompany": 1,
        "isApprover": True,
        "isAdmin": True,
        "exp": int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
        "iss": ISSUER,
        "aud": AUDIENCE,
    }

    def test_cabecera_del_token_real(self) -> None:
        """El `alg` es el nombre XML-DSig, no `HS256`."""
        cabecera_b64 = _token(_settings()).split(".")[0]
        cabecera = json.loads(base64.urlsafe_b64decode(cabecera_b64 + "=="))

        assert cabecera == {"alg": ALGORITMO_DOTNET, "typ": "JWT"}

    def test_acepta_un_token_con_la_forma_exacta_de_produccion(self) -> None:
        settings = _settings()
        claims = decode_token(_manual(self.PAYLOAD_PRODUCCION), settings)

        assert claims == Claims(
            username="mleandro@hypergis.pe",
            es_aprobador=True,
            nombre="MARLON LEANDRO RAMIREZ",
            empresa=1,
            es_admin=True,
        )

    def test_acepta_tambien_el_nombre_estandar_hs256(self) -> None:
        settings = _settings()
        claims = decode_token(
            _manual(self.PAYLOAD_PRODUCCION, algoritmo=ALGORITMO_ESTANDAR), settings
        )

        assert claims.username == "mleandro@hypergis.pe"

    def test_los_dos_nombres_producen_los_mismos_claims(self) -> None:
        settings = _settings()
        net = decode_token(_manual(self.PAYLOAD_PRODUCCION), settings)
        estandar = decode_token(
            _manual(self.PAYLOAD_PRODUCCION, algoritmo=ALGORITMO_ESTANDAR), settings
        )

        assert net == estandar

    def test_el_payload_generado_tiene_exactamente_los_claims_de_dotnet(self) -> None:
        payload = payload_como_emite_dotnet(USUARIO, _settings())

        # Sin `iat`/`nbf` ( .NET no los emite) y con los cinco claims de negocio.
        assert set(payload) == {
            "userid",
            "username",
            "usercompany",
            "isApprover",
            "isAdmin",
            "exp",
            "iss",
            "aud",
        }
        assert isinstance(payload["exp"], int)

    def test_ida_y_vuelta_con_la_firma_propia(self) -> None:
        """`firmar` y `decode_token` deben entenderse (valida el HMAC explícito)."""
        settings = _settings()
        claims = decode_token(_token(settings), settings)

        assert claims.username == USUARIO
        assert claims.nombre == "Marlon Leandro"

    def test_verificar_firma_devuelve_la_cabecera(self) -> None:
        cabecera = verificar_firma(_token(_settings()), CLAVE)

        assert cabecera["alg"] == ALGORITMO_DOTNET

    @pytest.mark.parametrize("algoritmo", ["none", "None", "RS256", "HS512", "ES256", ""])
    def test_rechaza_algoritmos_no_soportados(self, algoritmo: str) -> None:
        """Un `alg` distinto no debe colarse (confusión de algoritmos).

        "none" con firma vacía es el ataque clásico: el token viaja sin proteger.
        """
        settings = _settings()

        with pytest.raises(NoAutenticado, match=r"[Aa]lgoritmo"):
            decode_token(_manual(self.PAYLOAD_PRODUCCION, algoritmo=algoritmo, firma=""), settings)

    def test_rechaza_alg_none_firmado_con_la_clave_correcta(self) -> None:
        """Ni siquiera una firma válida se acepta si el `alg` no está soportado."""
        settings = _settings()

        with pytest.raises(NoAutenticado, match=r"[Aa]lgoritmo"):
            decode_token(_manual(self.PAYLOAD_PRODUCCION, algoritmo="none"), settings)

    def test_rechaza_un_payload_manipulado(self) -> None:
        """Cambiar el usuario sin re-firmar debe invalidar el token."""
        settings = _settings()
        original = _token(settings)
        cabecera, _, firma = original.split(".")
        otros_claims = dict(self.PAYLOAD_PRODUCCION) | {"userid": "otro@dominio.pe"}
        cuerpo = _b64url(json.dumps(otros_claims).encode("utf-8"))

        with pytest.raises(NoAutenticado, match="firma"):
            decode_token(f"{cabecera}.{cuerpo}.{firma}", settings)

    def test_rechaza_una_firma_de_otra_clave(self) -> None:
        settings = _settings()
        ajeno = _manual(self.PAYLOAD_PRODUCCION, clave="clave-de-otro-servicio")

        with pytest.raises(NoAutenticado, match="firma"):
            decode_token(ajeno, settings)

    def test_rechaza_un_token_con_partes_de_mas(self) -> None:
        settings = _settings()

        with pytest.raises(NoAutenticado, match="formato"):
            decode_token(f"{_token(settings)}.extra", settings)

    @pytest.mark.parametrize("claim", ["exp", "iss", "aud"])
    def test_exige_los_claims_obligatorios(self, claim: str) -> None:
        """`require` debe seguir vigente aunque la firma se valide aparte.

        Si no, un token sin caducidad pasaría y sería válido para siempre.
        """
        settings = _settings()
        payload = {k: v for k, v in self.PAYLOAD_PRODUCCION.items() if k != claim}

        with pytest.raises(NoAutenticado):
            decode_token(_manual(payload), settings)

    def test_es_insensible_al_relleno_base64url(self) -> None:
        """.NET no añade relleno `=`; hay que aceptarlo igual."""
        settings = _settings()
        token = _token(settings)

        assert "=" not in token
        assert decode_token(token, settings).username == USUARIO

    def test_token_firmado_con_pyjwt_tambien_vale(self) -> None:
        """Si algún día .NET cambiara a emitir `HS256`, seguimos funcionando."""
        settings = _settings()
        token = jwt.encode(dict(self.PAYLOAD_PRODUCCION), CLAVE, algorithm="HS256")

        assert decode_token(token, settings).es_aprobador is True


class TestExtraerToken:
    """Lectura de la cabecera `Authorization`."""

    @pytest.mark.parametrize(
        "cabecera",
        [
            "Bearer abc.def.ghi",
            "bearer abc.def.ghi",
            "BEARER abc.def.ghi",
            "  Bearer abc.def.ghi  ",
        ],
    )
    def test_acepta_el_esquema_bearer(self, cabecera: str) -> None:
        assert extraer_token(cabecera) == "abc.def.ghi"

    @pytest.mark.parametrize("cabecera", [None, "", "   ", "abc.def.ghi", "Basic abc"])
    def test_rechaza_cabeceras_invalidas(self, cabecera: str | None) -> None:
        with pytest.raises(NoAutenticado):
            extraer_token(cabecera)

    def test_rechaza_bearer_sin_token(self) -> None:
        with pytest.raises(NoAutenticado, match="no incluye el token"):
            extraer_token("Bearer    ")
