# 00 – Contexto del proyecto y hallazgos verificados

## 1. FormuFácil (sistema anfitrión)
- Plataforma de **formularios digitales**. Backend .NET 8 (`FormuFacil.API`, Clean-ish: `Application`, `Application.Core`, `Core.DTO`, `Utilitario`), EF Core sobre **SQL Server** `BDCHK_FORMUFACIL`.
- Un **formulario** (`FORMULARIO`) tiene *grupos de campos* (`FORMGRUPOCAMPO`, posición `HEADER`/pie) y *campos* (`FORMCAMPO`), y opcionalmente un **cuerpo checklist** (`CUERPOGRUPO` → `CUERPOGRUPOOPCION`).
- Un **registro/ítem** (`FORMITEM`) guarda valores en modelo **EAV**: `FORMITEMCAMPO` (valor por campo) y `FORMITEMCUERPO` (respuesta por opción de checklist: `cValor1` = `C` cumple / `N` no cumple / otro = no aplica).
- Cada formulario tiene un **prefijo** (`FORMULARIO.cPrefijo`, ej. `CHV`) que forma el **correlativo** del ítem (`CHV0000000001`).
- Formularios de ejemplo (BD real): 1092 Registro de Comprobantes · 1116 Registro de Comprobantes sin OC · **1121 Checklist de Cumplimiento** · 1122 Reporte CAS · 1123 Registro de Gases Vehiculares.

## 2. Tablas relevantes (columnas verificadas)
- `FORMULARIO`: eCodForm, eCodGrupo, cNombre, cDescripcion, cPrefijo, eLongitud, cActivo, eOrden, cWorkFlow, cDual, cAccion, **eCodEmpresa**, eCodFormPadre, cEnvio, cCierre, cPublico, cDescargable, cSoloLectura, …
- `USUARIO`: cUsername, **cCodTipo** (SUP/TIC/ADM/CON/…), cNombre, cEmail, cActivo, **eCodEmpresa**, **eCodArea**, cEspecial, …
- `USUARIOFORMULARIO`: eCodUsuarioForm, **eCodForm**, **cUsername**, **cEsAdmin**, **cUsaChatbot** (valores `'1'`/`'0'`, ver `SeguridadRepository.saveAsignarFormulario`).
- `FORMITEM`: eCodItem, eCodForm, cCorrelativo, cUsername (creador), **eCodArea**, cCodEstado, cFinalizado, cCompleto, fFecha, fFechaReg, … (los chatbots **no** leen esta tabla: usan `UFN_FORMITEM`, que expone `Estado`, `Anulado`, `Finalizado`).

## 3. Funciones de consulta (desde 2026-09-29 son DOS)
> **Diccionario de datos completo: `docs/09_DICCIONARIO_DATOS.md`.**
- `dbo.UFN_FORMITEM(@pCodForm, @pUsername)` → **cabecera** (1 fila por registro): `CodItem, Correlativo, Formulario, FechaRegistro, UsuarioCreador, UsuarioActualizador, Estado, Comentarios, Anulado (SI/NO), Finalizado (SI/NO), CodArea, CodEmpresa`. **Ya validada contra producción** (2026-09-29): exige `cUsaChatbot='1'` (`IF NOT EXISTS(...) RETURN`); `Estado`=`FORMITEM.cCodEstado` (código, no hay descripción legible en la función); `Anulado`/`Finalizado` derivan de `cAnulado`/`cFinalizado` (`'1'`→`SI`). Script: `docs/UFN_FORMITEM.sql`. Muestra: `docs/UFN_FORMITEM_SAMPLE.csv` (38 registros de "Registro de Comprobantes").
- `dbo.UFN_FORMITEM_DETALLE(@pCodForm, @pUsername)` → **detalle** (modelo largo, sección siguiente); también exige `cUsaChatbot='1'`. Script: `docs/UFN_FORMITEM_DETALLE.sql`; muestra: `docs/UFN_FORMITEM_DETALLE_SAMPLE.csv` (37 filas, ítem 210274 / CHV0000000001).
- `Anulado`, `Finalizado` y `Estado` son conceptos independientes; `Anulado`/`Finalizado` son booleanos `SI`/`NO` (ver `09 §4`).
- ✅ **Confirmado el 2026-09-29 con el script vigente (D36): la función SÍ filtra por registro.** El formulario debe estar `cActivo='1'` y sin padre; el resultado es la unión de (A) registros cuyo **creador es de la misma área** que el usuario y —salvo administradores o tipos `T/Q/CON/TIC/SUP`— **creados por él**, y (B) registros **no anulados** donde **participa en el workflow**. Los tipos `T`, `Q`, `CON`, `TIC`, `SUP` ven todo; los tipos `C`, `A`, `COM`, `ADM` ven un subconjunto. **Medido en el 1092:** 426 registros para `mleandro@hypergis.pe` (SUP) y `mochoa@agmr.ca` (TIC); **23** para `RUBEN.ROJO@MACONED.COM` (COM, área 73); **0** sin `cUsaChatbot` (`aarenas@agmr.ca`). El detalle **delega** en la cabecera, así que no pueden discrepar. Reproducible con `python -m scripts.check_alcance`. Ver `docs/04_SEGURIDAD.md §3`.

### 3.1 Modelo largo del detalle (`UFN_FORMITEM_DETALLE`)
Devuelve una fila por campo o respuesta de checklist:

| Columna | Significado |
|---|---|
| CodItem, Correlativo, FechaRegistro | Identidad del registro |
| CodCampo, NombreCampo, EtiquetaCampo | Campo (NombreCampo = código normalizado, ej. `MONTOBRUTOVALORIZADO`; para checklist es `UPPER(LEFT(sin_especiales(texto),20))`) |
| TipoDato | `TEXT`, `NUMERIC`, `USERLIST`, `CHECKLIST`, … (fecha/booleano por confirmar; ver `09 §3.1`) |
| Posicion | `CABECERA` \| `PIE` \| `CUERPO` (checklist) |
| Valor | `VARCHAR(400)` **siempre texto**. Checklist: `CUMPLE` / `NO CUMPLE` / `NO APLICA` |
| Grupo, OrdenGrupo, OrdenItem | Sección (ej. `COMPROMISOS SOCIALES`) y orden |

### Hallazgos (verificados el 2026-09-28 con conexión real)
1. ✅ **ACTUALIZACIÓN 2026-09-29: ambas funciones están verificadas contra el script de producción vigente**, con la puerta `cUsaChatbot='1'` (`IF NOT EXISTS(...) RETURN`) **y el filtro por registro de D36**. **Resuelto (T2.2/T2.6):** el alcance depende del tipo de usuario, su área y su participación en el workflow (tabla de reglas en `docs/04_SEGURIDAD.md §3`), y el detalle delega en la cabecera. Consecuencias verificadas: (a) un usuario `COM` ve un subconjunto estricto de lo que ve un `SUP` (23 de 426 en el 1092); (b) el **catálogo de campos también se acota** (34 campos para `SUP`/`TIC`, 33 para ese `COM`, 0 sin registros visibles); (c) un correlativo fuera del alcance se comporta como **inexistente**. **El chatbot delega en la función la seguridad**: siempre `UFN_FORMITEM(cod_form, username_del_JWT)`; nunca replica la regla ni consulta las tablas base.
2. Es una *multi-statement table-valued function* con `UNION` + `ORDER BY`: **no se puede filtrar eficientemente por dentro**; filtrar por `CodItem`/`Correlativo` sobre su resultado sigue materializando todo el formulario. Vigilar rendimiento con muchos registros (ver riesgo R3 en `01_SPEC.md`).
3. Form 1121 hoy: 3 ítems, 111 filas; `EMPRESACONTRATISTA` = `20513338881` en los 3; TipoDato: CHECKLIST 57, TEXT 33, NUMERIC 18, USERLIST 3.
4. Secciones del checklist 1121: `COMPROMISOS SOCIALES`, `CUMPLIMIENTO LABORAL Y PREVISIONAL`, `GARANTÍAS, SEGUROS Y OBLIGACIONES CONTRACTUALES`, `MEDIO AMBIENTE`, `SEGURIDAD Y SALUD OCUPACIONAL (SSO)`. **Contienen comas y acentos** → no partir por coma; comparar normalizando acentos/mayúsculas. ⚠️ **Cambian**: el 2026-09-29 la quinta sección se llamaba `SEGURIDAD, SALUD OCUPACIONAL Y MEDIO AMBIENTE (SSO)` y el equipo la renombró. El catálogo lo toma de la BD (no hay nombres en código), pero conviene no fijar los nombres en las pruebas.
5. Campos cabecera de 1121 (NombreCampo → etiqueta): USUARIO, EMPRESACONTRATISTA (RUC), NRODECONTRATOOC, OBJETODELSERVICIO, REAUSUARIAOPERACIN (Área usuaria/operación), NROVALORIZACIN, PERIODOVALORIZADO, MONEDA, **MONTOBRUTOVALORIZADO**, ADELANTOAMORTIZADO, TIPODEGARANTA, CARTAFIANZAMONTO, FONDODEGARANTA, OTRASDEDUCCIONES, MONTONETOAFACTURAR. Los `NombreCampo` **pierden caracteres especiales** (ej. `REAUSUARIAOPERACIN`): por eso el bot debe resolver campos por **etiqueta** además de nombre (catálogo, `buscar_campo`).

## 4. Regla de visibilidad de registros (informativa; la aplica `UFN_FORMITEM`)
> **Desde 2026-09-28 el chatbot NO implementa esta regla**: la aplica la función en producción. Se conserva como documentación y para diseñar pruebas. El chatbot solo exige `cUsaChatbot='1'` (§4, punto final).

Un usuario `U` (fila `USUARIO`) puede ver el ítem `I` (de formulario `F`) si:
1. `F.eCodForm ∈ { USUARIOFORMULARIO.eCodForm donde cUsername = U }`; **y**
2. Empresa: si `U.cCodTipo = 'SUP'` → sin filtro; si no → `F.eCodEmpresa = U.eCodEmpresa` (en el backend puede sobreescribirse con una empresa por defecto de configuración `cfgCompanyDefault`); **y**
3. Área: si `U.cCodTipo ∈ {SUP, TIC, ADM, CON}` **o** el usuario es *aprobador* (claim JWT `isApprover`) → sin filtro; si no → `I.eCodArea = U.eCodArea`.
4. Es *admin del formulario* si `USUARIOFORMULARIO.cEsAdmin='1'` (y tipo ≠ CON) o tipo = SUP (no restringe lectura, sí edición).
> **Para el chatbot** (decisión D12): los **usuarios del bot son exactamente quienes tienen `USUARIOFORMULARIO.cUsaChatbot = '1'`** (y `USUARIO.cActivo='1'`). Los formularios consultables por un usuario son aquellos donde tiene ese flag. Sin flag en ningún formulario → 403.

## 5. Autenticación del backend .NET (para reutilizarla)
- JWT **HMAC-SHA256**, firmado con clave simétrica `Jwt:Key`; `Issuer = https://formufacil.com`; `Audience = FormufacilCollector`; validación de issuer, audience, lifetime y firma.
- **Claims reales (verificados con un token de producción el 2026-09-29):** `userid` (username/email, ej. `mleandro@hypergis.pe`), `username` (nombre visible), `usercompany` (entero), `isApprover` (bool), `exp`, `iss`, `aud`. **No** incluye `usercode`, `canAccessInbox`, `iat` ni `nbf`.
- **⚠️ El `alg` de la cabecera no es `HS256`** sino el nombre XML-DSig
  `http://www.w3.org/2001/04/xmldsig-more#hmac-sha256` (es lo que escribe `JwtSecurityTokenHandler`),
  y PyJWT lo rechaza. La firma se valida explícitamente en `app/core/auth.py` (D33).
- El chatbot valida el mismo JWT (variables `JWT_KEY`, `JWT_ISSUER`, `JWT_AUDIENCE`; la clave la entrega el equipo).
  Para verificar un token real: `poetry run python -m scripts.make_token --verificar "<token>"`.
- El cliente (web/app) enviará `Authorization: Bearer <jwt>` al chatbot.

## 6. Valores esperados de referencia (CSV de ejemplo, ítem CHV0000000001)
Monto bruto valorizado = **2580** USD. Checklist (19 ítems): CUMPLE 15, NO CUMPLE 0, NO APLICA 4. Por sección: COMPROMISOS SOCIALES → CUMPLE 3, NO APLICA 1, NO CUMPLE 0. **La BD real puede haber cambiado** respecto al CSV; los tests de integración deben calcular la verdad con SQL directo (ver `07_GOLDEN_SET.md`).
