"""Puerta de acceso al bot y contexto de usuario (T2.1, `docs/04_SEGURIDAD.md §3`).

Modelo de dos capas:

1. **Esta capa (aplicación):** solo pueden usar el bot los usuarios con `USUARIO.cActivo='1'`
   y `USUARIOFORMULARIO.cUsaChatbot='1'` en al menos un formulario (D12). Sin flag ⇒ 403.
2. **SQL Server (producción):** las funciones `UFN_FORMITEM` / `UFN_FORMITEM_DETALLE` reciben
   siempre el `username` del JWT y aplican su propia seguridad (D10).

`UserContext` es inmutable y **se construye en el servidor**: el LLM y el cuerpo de la petición
nunca pueden cambiarlo (`04_SEGURIDAD.md §1`).
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine

from app.catalog.service import FormularioInfo
from app.catalog.service import formularios_habilitados as _formularios_habilitados
from app.core.errors import FormularioNoHabilitado, SinAccesoAlBot, SinRolAdministrador


@dataclass(frozen=True, slots=True)
class UserContext:
    """Identidad y alcance del usuario para todo el turno."""

    username: str
    es_aprobador: bool
    formularios: tuple[FormularioInfo, ...]
    #: Administrador del contexto por formulario (`isAdmin` del JWT, RF-26/D82).
    es_admin: bool = False

    @property
    def codigos_de_formulario(self) -> frozenset[int]:
        """Códigos de formulario consultables por el usuario."""
        return frozenset(formulario.cod_form for formulario in self.formularios)

    def puede_consultar(self, cod_form: int) -> bool:
        """`True` si el formulario está habilitado para el bot y este usuario."""
        return cod_form in self.codigos_de_formulario

    def formulario(self, cod_form: int) -> FormularioInfo | None:
        """Devuelve el formulario habilitado, o `None` si no lo está."""
        for formulario in self.formularios:
            if formulario.cod_form == cod_form:
                return formulario
        return None

    def exigir_acceso(self, cod_form: int) -> FormularioInfo:
        """Devuelve el formulario o lanza 403 (toda tool debe llamarlo antes de consultar)."""
        formulario = self.formulario(cod_form)
        if formulario is None:
            raise FormularioNoHabilitado(cod_form)
        return formulario

    def exigir_admin(self) -> None:
        """Exige el rol de administrador del contexto (403 si el JWT no lo trae; RF-26/D82)."""
        if not self.es_admin:
            raise SinRolAdministrador()


def load_user_context(
    username: str,
    *,
    es_aprobador: bool = False,
    es_admin: bool = False,
    engine: Engine | None = None,
) -> UserContext:
    """Construye el `UserContext` leyendo los formularios habilitados del usuario.

    Lanza `SinAccesoAlBot` (403) si el usuario no existe, está inactivo o no tiene
    `cUsaChatbot='1'` en ningún formulario. No se distingue el motivo para no revelar
    la existencia de usuarios.
    """
    limpio = (username or "").strip()
    if not limpio:
        raise SinAccesoAlBot()

    formularios = _formularios_habilitados(limpio, engine=engine)
    if not formularios:
        raise SinAccesoAlBot()

    return UserContext(
        username=limpio,
        es_aprobador=es_aprobador,
        formularios=tuple(sorted(formularios, key=lambda formulario: formulario.nombre)),
        es_admin=es_admin,
    )
