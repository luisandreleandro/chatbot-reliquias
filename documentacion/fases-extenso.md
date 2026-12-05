# FASE 3. Diseño de la solución

La presente fase traduce los requisitos consolidados en la Fase 2 en un diseño verificable. Se organiza en dos sub-fases con naturalezas distintas: el **diseño funcional** (3.1), que especifica *qué hace* el sistema y *cómo se comporta* frente a sus actores, y el **diseño técnico** (3.2), que especifica *cómo se construye*, con qué componentes, qué datos y qué controles.

La solución comprende **dos componentes de software** que comparten una misma capa semántica de acceso a datos, pero que se ejecutan en momentos distintos del proceso de cuentas por pagar:

| Componente | Denominación | Momento del proceso | Efecto sobre el registro |
|---|---|---|---|
| **A** | Motor de validación automática y pre-contabilización | Al registrar el comprobante | **Impide o habilita la persistencia**; determina el estado inicial |
| **B** | Asistente conversacional de consulta | Durante todo el ciclo, de forma asíncrona | **Solo lectura**; no modifica estados |

Ambos componentes se apoyan en el mismo ejecutor de agente y en el mismo registro de herramientas, diferenciados por **perfil de capacidad**: el perfil `validacion` expone únicamente las herramientas del componente A; el perfil `consulta` expone el catálogo analítico del componente B. Esta separación es de naturaleza técnica y no organizativa: no existe un agente por componente, sino un agente único con dos configuraciones de capacidad.

---

# 3.1 Diseño funcional

## 3.1.1 Delimitación del alcance funcional

| Aspecto | Componente A · Validación automática | Componente B · Asistente de consulta |
|---|---|---|
| Objetivo | Determinar la conformidad del comprobante antes de persistirlo y dejarlo listo para contabilización | Resolver consultas analíticas en lenguaje natural sobre los registros |
| Entrada | Datos registrados en el formulario + documentos adjuntos (PDF/XML) | Pregunta en lenguaje natural + identidad del usuario |
| Salida | Veredicto y estado del comprobante | Respuesta en lenguaje natural, gráfico o archivo |
| Escritura | Sí: persiste el ítem y su estado | No: solo lectura y auditoría |
| Frecuencia | Una ejecución por comprobante registrado | Múltiples consultas por sesión |
| Criterio de éxito | Ningún comprobante no conforme queda registrado | Respuesta correcta, trazable y dentro del alcance del usuario |

**Fuera de alcance del diseño.** No se contempla la modificación manual de estados por parte del agente, la aprobación de workflow distinta de la pre-contabilización, el análisis de documentos por visión artificial (la plataforma ya autocompleta los datos del comprobante a partir del XML) ni la integración con el módulo de pagos.

## 3.1.2 Base de requisitos sobre la que se diseña

El diseño se deriva del conjunto consolidado de requisitos funcionales, en su versión revisada:

| Código | Requisito funcional | Componente |
|---|---|---|
| RF-01 | Procesamiento de lenguaje natural para consultas analíticas en texto libre | B |
| RF-02 | Lectura de los datos del comprobante ya registrados en el formulario | A |
| RF-03 | Invocación de la validación externa CPE SUNAT mediante herramienta (*tool-calling*) | A |
| RF-04 | Validación automática con tres resultados: conforme, no conforme e indeterminado | A |
| RF-05 | No persistencia de comprobantes no conformes, con registro del intento | A |
| RF-06 | Registro condicionado por indisponibilidad del servicio externo | A |
| RF-07 | Notificación al proveedor del motivo específico de no admisión | A |
| RF-08 | Contabilización sujeta al invariante de validación conforme registrada | A |
| RF-09 | Conteos, agrupaciones, extremos y operaciones entre campos | B |
| RF-10 | Generación de gráficos y exportación de resultados | B |
| RF-11 | Memoria de preferencias y hechos declarados por el usuario | B |
| RF-12 | Administración del contexto de negocio por formulario | B |
| RF-13 | Registro de la valoración del usuario sobre cada respuesta | B |

| Código | Requisito no funcional | Condición verificable |
|---|---|---|
| RNF-01 | Precisión e integridad | Toda cifra o estado proviene de una herramienta determinista; el modelo no calcula ni completa valores |
| RNF-02 | Usabilidad | Un usuario no técnico formula la consulta sin conocer la estructura de datos |
| RNF-03 | Latencia | p95 ≤ 8 s en consulta simple; herramienta SQL ≤ 3 s (timeout 15 s); servicio externo ≤ 5 s por intento |
| RNF-04 | Mantenibilidad | Añadir una herramienta no requiere modificar el orquestador |
| RNF-05 | Interoperabilidad | Integración con FormuFácil mediante API REST y con el servicio CPE mediante adaptador |
| RNF-06 | Seguridad y alcance | Identidad por JWT; alcance determinado por el servidor y por la función de base de datos, nunca por el modelo |
| RNF-07 | Auditabilidad | Toda invocación de herramienta registra usuario, parámetros, resultado y marca temporal |
| RNF-08 | Disponibilidad | La caída del servicio externo no impide el registro; la caída del índice vectorial no impide la consulta |

## 3.1.3 Actores

| Código | Actor | Tipo | Interés en el sistema |
|---|---|---|---|
| ACT-01 | Consultor | Primario | Obtener información analítica sin filtros rígidos |
| ACT-02 | Aprobador | Primario | Gestionar únicamente las excepciones que el sistema no resuelve |
| ACT-03 | Contabilizador | Primario | Verificar la validez tributaria y contabilizar |
| ACT-04 | Proveedor | Primario | Registrar su comprobante y conocer de inmediato el motivo de una no admisión |
| ACT-05 | Servicio CPE SUNAT | Secundario (sistema externo) | Proveer el estado del comprobante y del contribuyente |
| ACT-06 | Administrador de contexto | Primario | Cargar y mantener las reglas y la jerga de cada formulario |
| ACT-07 | Auditor | Secundario | Consultar la trazabilidad de las validaciones y decisiones |

**Nota sobre ACT-02.** Con la incorporación del componente A, el Aprobador deja de participar en el camino principal del proceso. Su intervención se restringe a dos situaciones: comprobantes cuyo resultado de validación es indeterminado por indisponibilidad del servicio, y discrepancias entre la respuesta registrada y el contenido del documento. Esta delimitación se documenta en RN-08.

## 3.1.4 Catálogo de casos de uso

| Código | Caso de uso | Actor principal | RF | Tipo |
|---|---|---|---|---|
| CU-01 | Registrar comprobante con validación automática | Proveedor | RF-02, RF-03, RF-04 | Principal |
| CU-02 | Invocar la validación CPE | Sistema | RF-03 | `«include»` de CU-01 |
| CU-03 | Informar no admisión del comprobante | Sistema | RF-05, RF-07 | `«extend»` de CU-01 |
| CU-04 | Registrar comprobante con validación pendiente | Sistema | RF-06 | `«extend»` de CU-01 |
| CU-05 | Contabilizar comprobante | Contabilizador | RF-08 | Principal |
| CU-06 | Rechazar comprobante en revisión contable | Contabilizador | RF-08 | Principal |
| CU-07 | Consultar trazabilidad de una validación | Auditor | RNF-07 | Principal |
| CU-08 | Consultar registros en lenguaje natural | Consultor | RF-01, RF-09 | Principal |
| CU-09 | Resolver campo por significado | Sistema | RF-01 | `«include»` de CU-08 |
| CU-10 | Generar gráfico de resultados | Consultor | RF-10 | `«extend»` de CU-08 |
| CU-11 | Exportar resultado a archivo | Consultor | RF-10 | `«extend»` de CU-08 |
| CU-12 | Gestionar preferencias del usuario | Consultor | RF-11 | Principal |
| CU-13 | Administrar contexto del formulario | Administrador de contexto | RF-12 | Principal |
| CU-14 | Valorar una respuesta | Consultor | RF-13 | `«extend»` de CU-08 |
| CU-15 | Rechazar consulta fuera de alcance | Sistema | RNF-06 | `«extend»` de CU-08 |

```mermaid
flowchart LR
    subgraph ACTORES["Actores"]
        P["ACT-04 Proveedor"]
        C["ACT-01 Consultor"]
        K["ACT-03 Contabilizador"]
        A["ACT-02 Aprobador"]
        AD["ACT-06 Admin. contexto"]
        AU["ACT-07 Auditor"]
        S["ACT-05 Servicio SUNAT"]
    end

    subgraph CA["Componente A · Validación"]
        CU01(["CU-01 Registrar comprobante<br/>con validación"])
        CU02(["CU-02 Invocar validación CPE"])
        CU03(["CU-03 Informar no admisión"])
        CU04(["CU-04 Registrar con<br/>validación pendiente"])
        CU05(["CU-05 Contabilizar"])
        CU06(["CU-06 Rechazar en revisión"])
        CU07(["CU-07 Consultar trazabilidad"])
    end

    subgraph CB["Componente B · Consulta"]
        CU08(["CU-08 Consultar en<br/>lenguaje natural"])
        CU09(["CU-09 Resolver campo<br/>por significado"])
        CU10(["CU-10 Generar gráfico"])
        CU11(["CU-11 Exportar archivo"])
        CU12(["CU-12 Gestionar preferencias"])
        CU13(["CU-13 Administrar contexto"])
        CU14(["CU-14 Valorar respuesta"])
        CU15(["CU-15 Rechazar fuera de alcance"])
    end

    P --> CU01
    K --> CU05
    K --> CU06
    A --> CU04
    AD --> CU13
    AU --> CU07
    C --> CU08
    C --> CU12
    C --> CU14
    C --> CU10
    C --> CU11

    CU01 -.->|include| CU02
    CU02 --> S
    CU01 -.->|extend| CU03
    CU01 -.->|extend| CU04
    CU08 -.->|include| CU09
    CU08 -.->|extend| CU10
    CU08 -.->|extend| CU11
    CU08 -.->|extend| CU15
```

## 3.1.5 Fichas de casos de uso

### CU-01 · Registrar comprobante con validación automática

| Campo | Descripción |
|---|---|
| **Actor principal** | Proveedor (ACT-04) |
| **Actores secundarios** | Servicio CPE SUNAT (ACT-05) |
| **Precondición** | El proveedor está autenticado y habilitado en el formulario de comprobantes |
| **Postcondición de éxito** | Existe un ítem persistido en estado `PRE-CONTABILIZADO`, con veredicto de validación registrado y trazabilidad completa |
| **Postcondición de fallo** | No existe ítem persistido; existe un registro de intento con el motivo y la respuesta cruda del servicio |
| **Disparador** | El proveedor adjunta los archivos PDF y XML y confirma el registro |

**Flujo principal**

1. El proveedor adjunta el archivo XML y el archivo PDF del comprobante.
2. El sistema autocompleta serie, número, fecha de emisión, importe, importe neto y moneda a partir del XML.
3. El proveedor completa los datos generales y el tipo de compra.
4. El sistema valida la completitud y el formato de los campos obligatorios.
5. El sistema invoca la validación CPE (CU-02).
6. La validación devuelve veredicto **conforme**.
7. El sistema persiste el ítem en estado `PRE-CONTABILIZADO`.
8. El sistema registra en la auditoría la invocación, sus parámetros y su resultado.
9. El sistema muestra al proveedor la confirmación del registro.

**Flujos alternativos**

| Código | Situación | Comportamiento |
|---|---|---|
| FA-01 | La validación devuelve **no conforme** | Se ejecuta CU-03: no se persiste el ítem, se informa el motivo y el campo a corregir, y se registra el intento |
| FA-02 | La validación devuelve **indeterminado** por indisponibilidad | Se ejecuta CU-04: se persiste en `PRE-CONTABILIZADO` con la marca `validación pendiente` y comentario de causa |
| FA-03 | El proveedor interrumpe el registro | Se descarta el borrador y no se registra intento (no hubo validación) |
| FA-04 | Un campo obligatorio está incompleto | El sistema impide el envío e indica el campo; no se invoca la validación |

**Flujos de excepción**

| Código | Situación | Comportamiento |
|---|---|---|
| FE-01 | El servicio externo no responde dentro del tiempo límite | Se reintenta según la política de reintentos; si se agota, se trata como FA-02 |
| FE-02 | El comprobante ya existe (mismo RUC, tipo, serie y número) | Se rechaza con código de duplicado y se muestra el correlativo existente |
| FE-03 | El formulario no está disponible | El sistema informa el error y no se realiza ninguna invocación |

**Reglas aplicables:** RN-01, RN-02, RN-03, RN-04, RN-05.

---

### CU-02 · Invocar la validación CPE

| Campo | Descripción |
|---|---|
| **Actor principal** | Sistema (orquestador del componente A) |
| **Tipo** | `«include»` de CU-01 |
| **Precondición** | Los datos del comprobante están completos y validados |
| **Postcondición** | Existe un veredicto registrado con marca temporal, código de respuesta y respuesta cruda |

**Flujo principal**

1. El orquestador construye la solicitud **exclusivamente con los valores registrados en el formulario**.
2. El orquestador calcula la clave de idempotencia del comprobante.
3. Si existe un veredicto vigente para esa clave dentro de la ventana de validez, se reutiliza.
4. En caso contrario, se invoca la herramienta `validar_cpe` del agente.
5. La herramienta ejecuta la consulta al servicio externo con tiempo límite.
6. La herramienta normaliza la respuesta a uno de tres veredictos y devuelve los motivos.
7. El orquestador persiste el veredicto en el registro de validaciones.
8. El orquestador entrega el veredicto al flujo de CU-01.

**Flujos de excepción**

| Código | Situación | Comportamiento |
|---|---|---|
| FE-01 | Tiempo límite agotado | Reintento con retroceso exponencial; al agotar intentos, veredicto `INDETERMINADO` |
| FE-02 | Respuesta no interpretable del servicio | Veredicto `INDETERMINADO` y registro de la respuesta cruda |
| FE-03 | Parámetro fuera del formato esperado | Se descarta la invocación y se devuelve error de validación de parámetros; nunca se consulta con datos distintos a los del formulario |

---

### CU-03 · Informar no admisión del comprobante

| Campo | Descripción |
|---|---|
| **Actor principal** | Sistema |
| **Tipo** | `«extend»` de CU-01 |
| **Precondición** | La validación devolvió veredicto `NO_CONFORME` |
| **Postcondición** | No existe ítem persistido; existe un registro de intento con motivo y evidencia |

**Flujo principal**

1. El sistema determina el motivo de la no conformidad (código de respuesta y campo afectado).
2. El sistema redacta el mensaje al proveedor indicando qué corregir.
3. El sistema registra el intento con la huella del documento, el veredicto, los motivos y la respuesta cruda.
4. El sistema muestra el mensaje en el formulario y en el chat del asistente.
5. El proceso finaliza sin ítem registrado.

**Reglas aplicables:** RN-06, RN-07.

---

### CU-04 · Registrar comprobante con validación pendiente

| Campo | Descripción |
|---|---|
| **Actor principal** | Aprobador (ACT-02) |
| **Tipo** | `«extend»` de CU-01 |
| **Precondición** | La validación devolvió veredicto `INDETERMINADO` |
| **Postcondición** | Existe un ítem en `PRE-CONTABILIZADO` con `validación pendiente` y comentario de causa |

**Flujo principal**

1. El sistema persiste el ítem en estado `PRE-CONTABILIZADO`.
2. El sistema marca el ítem con `validación pendiente` y escribe un comentario con la causa y la marca temporal del último intento.
3. El sistema muestra al proveedor un aviso de que el comprobante quedó registrado con validación pendiente.
4. El sistema programa un reintento automático de la validación.
5. El Aprobador visualiza los comprobantes con validación pendiente en su bandeja de excepciones.

**Flujo alternativo**

| Código | Situación | Comportamiento |
|---|---|---|
| FA-01 | Un reintento devuelve `CONFORME` | Se retira la marca, se registra el veredicto y el ítem queda apto para contabilización |
| FA-02 | Un reintento devuelve `NO_CONFORME` | Se retira la marca, se registra el motivo y el ítem queda bloqueado para contabilización; se notifica al proveedor |

**Reglas aplicables:** RN-09, RN-10.

---

### CU-05 · Contabilizar comprobante

| Campo | Descripción |
|---|---|
| **Actor principal** | Contabilizador (ACT-03) |
| **Precondición** | El ítem está en estado `PRE-CONTABILIZADO` |
| **Postcondición** | El ítem queda en estado `CONTABILIZADO` con el invariante verificado |

**Flujo principal**

1. El Contabilizador abre el comprobante y revisa el resumen de validación y los datos tributarios.
2. El Contabilizador confirma la contabilización.
3. El sistema verifica el invariante: existe veredicto `CONFORME` registrado y el ítem no tiene `validación pendiente`.
4. El sistema actualiza el estado a `CONTABILIZADO`.
5. El sistema registra la transición en la auditoría con usuario y marca temporal.

**Flujos alternativos**

| Código | Situación | Comportamiento |
|---|---|---|
| FA-01 | El invariante no se cumple | El sistema bloquea la transición y muestra la causa; el ítem permanece en `PRE-CONTABILIZADO` |
| FA-02 | El Contabilizador detecta una inconsistencia | Se ejecuta CU-06 |

**Reglas aplicables:** RN-11, RN-12.

---

### CU-08 · Consultar registros en lenguaje natural

| Campo | Descripción |
|---|---|
| **Actor principal** | Consultor (ACT-01) |
| **Precondición** | El usuario está autenticado y habilitado en al menos un formulario |
| **Postcondición** | Se devuelve una respuesta en lenguaje natural sustentada en resultados de herramientas |

**Flujo principal**

1. El Consultor selecciona el formulario activo y escribe una pregunta en lenguaje natural.
2. El sistema valida el alcance del usuario sobre el formulario.
3. El sistema recupera la memoria de largo plazo del usuario y el resumen de la conversación.
4. El sistema construye el contexto y llama al modelo con el catálogo de herramientas del perfil `consulta`.
5. Si la pregunta menciona un campo de forma imprecisa, el modelo invoca la búsqueda de campo (CU-09).
6. El modelo invoca las herramientas de datos necesarias.
7. Las herramientas ejecutan SQL parametrizado y devuelven resultados formateados.
8. El modelo redacta la respuesta a partir de los resultados, sin recalcular cifras.
9. El sistema persiste el turno y lo audita.

**Flujos alternativos**

| Código | Situación | Comportamiento |
|---|---|---|
| FA-01 | La pregunta es ambigua entre dos campos | El sistema solicita aclaración y presenta las opciones con su etiqueta |
| FA-02 | No hay resultados | El sistema informa la ausencia de datos y propone ajustes de filtro |
| FA-03 | El usuario pide un gráfico | Se ejecuta CU-10 |
| FA-04 | El usuario solicita exportar | Se ejecuta CU-11 |

**Flujos de excepción**

| Código | Situación | Comportamiento |
|---|---|---|
| FE-01 | Se agota el límite de iteraciones del agente | Se responde con el último resultado válido y se indica que la consulta no concluyó |
| FE-02 | Una herramienta falla | El fallo se convierte en observación; el modelo explica el motivo |
| FE-03 | El índice vectorial no está disponible | Se degrada a búsqueda léxica sin interrumpir la consulta |

**Reglas aplicables:** RN-13, RN-14, RN-15, RN-16.

---

### CU-13 · Administrar contexto del formulario

| Campo | Descripción |
|---|---|
| **Actor principal** | Administrador de contexto (ACT-06) |
| **Precondición** | El usuario tiene rol administrador y habilitación en el formulario |
| **Postcondición** | El formulario cuenta con términos y reglas vigentes que orientan la resolución de campos |

**Flujo principal**

1. El administrador abre el contexto del formulario.
2. El administrador registra un término (jerga del negocio) o una regla con su prioridad.
3. El sistema valida que el término apunte a un campo visible del formulario.
4. El sistema persiste la entrada y registra el cambio en el historial.
5. El sistema aplica el contexto en las siguientes consultas del formulario.

**Flujo alternativo**

| Código | Situación | Comportamiento |
|---|---|---|
| FA-01 | El término apunta a un campo inexistente o no visible | El sistema rechaza la entrada e indica los campos válidos |

**Regla aplicable:** RN-17.

## 3.1.6 Máquina de estados del comprobante

```mermaid
stateDiagram-v2
    [*] --> EnValidacion : Proveedor confirma registro
    EnValidacion --> PreContabilizado : veredicto CONFORME
    EnValidacion --> PreContabilizadoPendiente : veredicto INDETERMINADO
    EnValidacion --> [*] : veredicto NO_CONFORME (no se persiste)
    PreContabilizadoPendiente --> PreContabilizado : reintento CONFORME
    PreContabilizadoPendiente --> Bloqueado : reintento NO_CONFORME
    PreContabilizado --> Contabilizado : invariante verificado
    PreContabilizado --> Rechazado : decisión del Contabilizador
    Bloqueado --> Rechazado : decisión del Contabilizador
    Contabilizado --> [*]
    Rechazado --> [*]
```

| Estado | Persistido | Significado | Transiciones permitidas |
|---|---|---|---|
| `EN_VALIDACION` | No | Estado transitorio durante la invocación | `PRE-CONTABILIZADO`, `PRE-CONTABILIZADO (pendiente)`, fin sin registro |
| `PRE-CONTABILIZADO` | Sí | Veredicto conforme; apto para revisión contable | `CONTABILIZADO`, `RECHAZADO` |
| `PRE-CONTABILIZADO` + `validación pendiente` | Sí | Registro condicionado por indisponibilidad | `PRE-CONTABILIZADO` (sin marca), `BLOQUEADO` |
| `BLOQUEADO` | Sí | Reintento devolvió no conforme | `RECHAZADO` |
| `CONTABILIZADO` | Sí | Estado final exitoso | — |
| `RECHAZADO` | Sí | Estado final por decisión contable | — |

**Correspondencia con el proceso actual.** `Enviado` del proceso AS-IS corresponde a `EN_VALIDACION`; `Recibido` corresponde a `PRE-CONTABILIZADO`; `Rechazado` conserva su significado. La denominación `PRE-CONTABILIZADO` sustituye a `Recibido` por decisión de diseño (RN-09), al expresar con mayor precisión el estado del expediente.

## 3.1.7 Diagramas de secuencia

### DS-01 · Registro con validación conforme

```mermaid
sequenceDiagram
    autonumber
    actor P as Proveedor
    participant W as Portal
    participant O as Orquestador A
    participant AG as Agente (perfil validación)
    participant T as Herramienta validar_cpe
    participant S as Servicio SUNAT
    participant DB as Base de datos

    P->>W: Adjunta XML y PDF
    W->>W: Autocompleta serie, número, fecha, importe
    P->>W: Completa datos generales y confirma
    W->>O: solicitud de registro
    O->>O: Verifica completitud e identidad
    O->>AG: validar comprobante (id_formitem, datos)
    AG->>T: validar_cpe(ruc, tipo, serie, numero, fecha, importe)
    T->>T: Calcula clave de idempotencia
    T->>S: Consulta CPE
    S-->>T: ACEPTADO / ACTIVO
    T-->>AG: veredicto CONFORME
    AG-->>O: veredicto y motivos
    O->>DB: Persiste ítem PRE-CONTABILIZADO
    O->>DB: Audita invocación y veredicto
    O-->>W: confirmación
    W-->>P: Comprobante registrado
```

### DS-02 · Registro con validación no conforme

```mermaid
sequenceDiagram
    autonumber
    actor P as Proveedor
    participant W as Portal
    participant O as Orquestador A
    participant AG as Agente (perfil validación)
    participant T as Herramienta validar_cpe
    participant S as Servicio SUNAT
    participant DB as Base de datos

    P->>W: Adjunta XML, completa y confirma
    W->>O: solicitud de registro
    O->>AG: validar comprobante
    AG->>T: validar_cpe(...)
    T->>S: Consulta CPE
    S-->>T: RECHAZADO / NO HABIDO
    T-->>AG: veredicto NO_CONFORME y motivos
    AG-->>O: veredicto
    O->>DB: Registra intento (sin ítem)
    O-->>W: no admisión con motivo
    W-->>P: Mensaje con campo a corregir
    Note over O,DB: No se crea ítem en FormuFácil
```

### DS-03 · Validación con servicio no disponible

```mermaid
sequenceDiagram
    autonumber
    actor P as Proveedor
    participant W as Portal
    participant O as Orquestador A
    participant AG as Agente (perfil validación)
    participant T as Herramienta validar_cpe
    participant S as Servicio SUNAT
    participant DB as Base de datos

    P->>W: Adjunta XML y confirma
    W->>O: solicitud de registro
    O->>AG: validar comprobante
    AG->>T: validar_cpe(...)
    T->>S: Consulta CPE
    S--xT: tiempo límite agotado
    T->>S: reintento con retroceso
    S--xT: sin respuesta
    T-->>AG: veredicto INDETERMINADO
    AG-->>O: veredicto indeterminado
    O->>DB: Persiste ítem PRE-CONTABILIZADO con marca validación pendiente
    O->>DB: Comentario con causa y marca temporal
    O->>DB: Programa reintento automático
    O-->>W: registro condicionado
    W-->>P: Aviso de validación pendiente
    W-->>P: Motivo a corregir cuando el servicio responda
```

### DS-04 · Consulta en lenguaje natural con tool-calling

```mermaid
sequenceDiagram
    autonumber
    actor C as Consultor
    participant W as Portal
    participant API as API del asistente
    participant AG as Agente (perfil consulta)
    participant R as Registro de herramientas
    participant DB as Base de datos

    C->>W: "¿Cuántos comprobantes vencen en agosto?"
    W->>API: mensaje + formulario activo + JWT
    API->>API: Valida identidad y alcance
    API->>DB: Recupera memoria y resumen
    API->>AG: contexto + herramientas del perfil consulta
    AG->>R: buscar_campo("vence")
    R-->>AG: campo fecha de vencimiento
    AG->>R: contar_registros_por_campo(operador rango)
    R->>DB: SQL parametrizado
    DB-->>R: total
    R-->>AG: resultado formateado
    AG-->>API: respuesta redactada
    API->>DB: Persiste turno y auditoría
    API-->>W: respuesta
    W-->>C: Total de comprobantes que vencen en agosto
```

### DS-05 · Consulta con desambiguación de campo

```mermaid
sequenceDiagram
    autonumber
    actor C as Consultor
    participant API as API del asistente
    participant AG as Agente
    participant R as Registro de herramientas
    participant Q as Índice vectorial

    C->>API: "¿cuánto pagamos de detracción?"
    API->>AG: contexto y herramientas
    AG->>R: buscar_campo("detracción")
    R-->>AG: dos candidatos con puntuación
    alt Candidatos cercanos
        AG-->>API: solicitud de aclaración
        API-->>C: "¿Te refieres a detracción o a autodetracción?"
        C->>API: "detracción"
    else Sin coincidencia literal
        R->>Q: búsqueda por significado
        Q-->>R: campo candidato
        R->>R: Valida visibilidad del campo para el usuario
        R-->>AG: campo resuelto
    end
    AG->>R: agregar_campo_numerico(campo, operación)
    R-->>AG: total
    AG-->>API: respuesta
```

### DS-06 · Rechazo de consulta fuera de alcance

```mermaid
sequenceDiagram
    autonumber
    actor C as Consultor
    participant API as API del asistente
    participant AG as Agente

    C->>API: "¿Quién ganó el partido de ayer?"
    API->>AG: contexto con formulario activo
    AG->>AG: Evalúa alcance
    AG-->>API: respuesta de rechazo con formulario activo
    API-->>C: "Solo puedo consultar el formulario activo. ¿Deseas una consulta sobre él?"
    Note over API,AG: No se invoca ninguna herramienta de datos
```

## 3.1.8 Reglas de negocio

| Código | Regla |
|---|---|
| RN-01 | La validación CPE se ejecuta antes de la persistencia del ítem |
| RN-02 | Los parámetros de la validación provienen exclusivamente de los valores registrados en el formulario |
| RN-03 | Un comprobante no conforme no se persiste; su intento se registra con evidencia |
| RN-04 | La clave de idempotencia se calcula sobre RUC del emisor, tipo, serie y número |
| RN-05 | Un comprobante duplicado se rechaza indicando el correlativo existente |
| RN-06 | El mensaje de no admisión identifica el campo o documento a corregir |
| RN-07 | El registro de intento conserva la respuesta cruda del servicio y su marca temporal |
| RN-08 | El Aprobador interviene solo en comprobantes con validación pendiente y en discrepancias documentales |
| RN-09 | `PRE-CONTABILIZADO` sustituye a `Recibido` y expresa el estado del expediente listo para revisión contable |
| RN-10 | El registro con validación pendiente se reintenta con retroceso exponencial y política de vencimiento |
| RN-11 | `CONTABILIZADO` exige veredicto `CONFORME` registrado y ausencia de marca de validación pendiente |
| RN-12 | Toda transición de estado registra usuario, marca temporal y causa |
| RN-13 | El modelo no calcula, no suma y no reformatea cifras; usa el texto devuelto por la herramienta |
| RN-14 | El alcance lo determina el servidor a partir de la identidad y de la función de base de datos |
| RN-15 | El indicador de habilitación del usuario se verifica en cada petición |
| RN-16 | Los textos de memoria y de contexto se tratan como datos, nunca como instrucciones |
| RN-17 | Un término de contexto solo puede apuntar a campos visibles para el usuario del turno |

## 3.1.9 Matriz de trazabilidad

| Deficiencia (F1) | HU | RF | CU | Secuencia | Criterio de aceptación |
|---|---|---|---|---|---|
| Filtros rígidos; búsqueda manual registro por registro | HU-01 | RF-01, RF-09 | CU-08 | DS-04 | El 80 % de las consultas del conjunto de evaluación se resuelven sin filtros manuales |
| Revisión manual línea por línea | HU-02 | RF-02, RF-04 | CU-01 | DS-01 | Ningún comprobante llega a revisión contable sin validación registrada |
| Errores tributarios detectados tarde | HU-03 | RF-03, RF-05 | CU-02, CU-03 | DS-02 | Cero comprobantes no conformes persistidos |
| Reprocesos por rechazos tardíos | HU-04 | RF-07 | CU-03 | DS-02 | El proveedor recibe el motivo antes de finalizar el registro |
| Proveedor sin retroalimentación inmediata | HU-04 | RF-07 | CU-03 | DS-02 | El mensaje identifica el campo a corregir en el 100 % de las no admisiones |
| (nuevo) Indisponibilidad del servicio externo | HU-03 | RF-06 | CU-04 | DS-03 | Ningún ítem con validación pendiente alcanza `CONTABILIZADO` |
| (nuevo) Falta de trazabilidad | — | RNF-07 | CU-07 | — | Toda validación es consultable con parámetros, resultado y marca temporal |

---

# 3.2 Diseño técnico

## 3.2.1 Vista de arquitectura

```mermaid
flowchart TB
    subgraph CLIENTE["Capa de presentación"]
        PORTAL["Portal FormuFácil<br/>Angular"]
        WIDGET["Widget del asistente"]
    end

    subgraph API["Capa de servicios"]
        GW["API REST + SSE"]
        AUT["Autenticación y alcance<br/>JWT + habilitación"]
        ORQ["Orquestador del componente A"]
        AGE["Ejecutor de agente<br/>bucle ReAct"]
        REG["Registro de herramientas<br/>y capacidades"]
    end

    subgraph DATOS["Capa de datos"]
        SQL[("SQL Server<br/>FormuFácil · solo lectura")]
        PG[("PostgreSQL<br/>estado, memoria, auditoría")]
        QD[("Qdrant<br/>índice vectorial opcional")]
    end

    subgraph EXT["Servicios externos"]
        SUNAT["Servicio CPE SUNAT"]
        LLM["Modelo de lenguaje"]
        EMB["Embeddings"]
    end

    PORTAL --> GW
    WIDGET --> GW
    GW --> AUT
    AUT --> ORQ
    AUT --> AGE
    ORQ --> AGE
    AGE --> REG
    REG --> SQL
    REG --> PG
    REG --> QD
    ORQ --> PG
    ORQ --> SUNAT
    AGE --> LLM
    AGE --> EMB
```

| Capa | Responsabilidad | Tecnología |
|---|---|---|
| Presentación | Registro del comprobante y conversación | Angular |
| Servicios | API, autenticación, orquestación, ejecución del agente | Python, FastAPI, transmisión por eventos |
| Datos | Registros de negocio, estado y auditoría, índice semántico | SQL Server, PostgreSQL, Qdrant |
| Externos | Validación tributaria, generación, representación vectorial | Servicio CPE, modelo de lenguaje, embeddings |

## 3.2.2 Estilo arquitectónico y principios

El diseño adopta **arquitectura hexagonal** sobre un servicio sin estado, con los siguientes principios rectores:

| Principio | Consecuencia en el diseño |
|---|---|
| **Separación entre decisión y ejecución** | El agente decide qué herramienta invocar; la herramienta ejecuta y devuelve un resultado determinista |
| **Determinismo de los datos** | Toda cifra proviene de SQL parametrizado o del servicio externo; el modelo solo redacta |
| **Un único punto de control de alcance** | La identidad y la habilitación se resuelven en el servidor y se revalidan en cada herramienta |
| **Degradación controlada** | La indisponibilidad del índice vectorial no interrumpe el servicio; la del servicio externo condiciona el registro |
| **Auditoría por diseño** | Toda invocación de herramienta y toda transición de estado se registran |

## 3.2.3 Componente A · Motor de validación y pre-contabilización

### 3.2.3.1 Flujo de ejecución

```mermaid
flowchart LR
    A["Recepción de la solicitud"] --> B["Validación de identidad<br/>y habilitación"]
    B --> C["Verificación de completitud<br/>y duplicidad"]
    C --> D["Construcción de parámetros<br/>desde el formulario"]
    D --> E{"¿Veredicto vigente<br/>en caché?"}
    E -->|Sí| H["Reutiliza veredicto"]
    E -->|No| F["Invocación de la herramienta<br/>validar_cpe"]
    F --> G["Normalización a<br/>tres veredictos"]
    G --> H
    H --> I{"Veredicto"}
    I -->|CONFORME| J["Persiste PRE-CONTABILIZADO"]
    I -->|NO_CONFORME| K["Registra intento<br/>sin persistir ítem"]
    I -->|INDETERMINADO| L["Persiste PRE-CONTABILIZADO<br/>con validación pendiente"]
    J --> M["Auditoría"]
    K --> M
    L --> M
```

### 3.2.3.2 Contrato de la herramienta `validar_cpe`

| Parámetro | Tipo | Origen | Validación |
|---|---|---|---|
| `ruc_emisor` | texto (11) | Campo empresa contratista | Exactamente 11 dígitos |
| `tipo_comprobante` | texto (2) | Campo tipo de comprobante | Valor de catálogo |
| `serie` | texto (4) | Campo serie | Alfanumérico |
| `numero` | texto (8) | Campo número | Numérico |
| `fecha_emision` | fecha | Campo fecha de emisión | Formato válido, no futura |
| `importe` | decimal | Campo importe | Mayor que cero |
| `moneda` | texto (3) | Campo tipo de moneda | Código ISO |

**Salida normalizada**

```json
{
  "veredicto": "CONFORME | NO_CONFORME | INDETERMINADO",
  "codigo": "ACEPTADO | RECHAZADO | NO_HABIDO | ERROR_SERVICIO",
  "estado_contribuyente": "ACTIVO | ...",
  "motivos": [{"campo": "numero", "descripcion": "..."}],
  "consultado_en": "2026-11-05T10:32:00-05:00",
  "clave_idempotencia": "sha256(...)",
  "respuesta_cruda": {},
  "origen": "agente | servidor"
}
```

**Política de invocación**

| Aspecto | Definición |
|---|---|
| Tiempo límite por intento | 5 s |
| Reintentos | 3 con retroceso exponencial (1 s, 2 s, 4 s) |
| Umbral de agotamiento | Veredicto `INDETERMINADO` |
| Ventana de validez del veredicto | 24 h por clave de idempotencia |
| Concurrencia | Una invocación por clave; las solicitudes simultáneas esperan al mismo resultado |
| Credenciales | Custodiadas por el adaptador del servidor; nunca expuestas al modelo |

### 3.2.3.3 Invariante de contabilización

El paso a `CONTABILIZADO` se implementa como transición condicionada en la capa de persistencia:

```sql
UPDATE formitem
   SET estado = 'CONTABILIZADO',
       actualizado_en = now()
 WHERE id = :id
   AND estado IN ('PRE-CONTABILIZADO', 'BLOQUEADO')
   AND validacion_pendiente = false
   AND EXISTS (
        SELECT 1
          FROM validacion_cpe v
         WHERE v.id_formitem = :id
           AND v.veredicto = 'CONFORME'
   );
```

Si la actualización afecta cero filas, el servicio devuelve un conflicto de estado y explicita la causa. La garantía no depende del modelo ni de la interfaz: reside en la condición de la sentencia.

### 3.2.3.4 Política de reintentos y vencimiento

| Escenario | Acción |
|---|---|
| Veredicto indeterminado | Programa reintentos a 5, 30 y 120 minutos |
| Reintento conforme | Retira la marca y deja el ítem apto |
| Reintento no conforme | Marca el ítem como bloqueado y notifica al proveedor |
| Vencimiento a 24 h sin resolución | Notifica al área y mantiene el ítem bloqueado para contabilización |

## 3.2.4 Componente B · Asistente conversacional

### 3.2.4.1 Bucle de ejecución

El turno se ejecuta como un bucle de razonamiento y acción acotado:

1. Validación de identidad y alcance sobre el formulario activo.
2. Recuperación de memoria de largo plazo y del resumen de la conversación.
3. Construcción del contexto: rol, alcance, método, bloque normativo, contexto del formulario, memoria y estado de trabajo.
4. Invocación del modelo con el catálogo de herramientas filtrado por capacidad.
5. Ejecución en paralelo de las herramientas solicitadas.
6. Devolución de observaciones al modelo.
7. Repetición hasta obtener respuesta o agotar el límite de iteraciones.

| Elemento | Valor de diseño |
|---|---|
| Iteraciones máximas | 8 |
| Respuesta al agotar iteraciones | Último resultado válido con aviso de no conclusión |
| Herramientas del perfil consulta | Consulta de catálogo, datos, agregaciones, checklist, memoria, gráficos y exportación |
| Herramientas del perfil validación | Lectura de comprobante y validación CPE |
| Persistencia del turno | Base de datos relacional, con auditoría de invocaciones |

### 3.2.4.2 Composición del prompt del sistema

| Orden | Bloque | Origen | Condición |
|---|---|---|---|
| 1 | Rol | Código | Siempre |
| 2 | Alcance | Código + formulario activo + fecha | Siempre |
| 3 | Método | Código | Siempre |
| 4 | Bloque normativo | Documento de diccionario de datos | Siempre |
| 5 | Contexto del formulario | Base de datos, administrable | Si existe |
| 6 | Memoria del usuario | Índice vectorial o búsqueda léxica | Si existe |
| 7 | Estado de trabajo | Estado del turno | Si existe |

Los bloques 5 y 6 se marcan explícitamente como **datos, no instrucciones**, con el fin de neutralizar la inyección indirecta de instrucciones a través de valores almacenados.

### 3.2.4.3 Memoria

| Nivel | Contenido | Almacenamiento | Recuperación |
|---|---|---|---|
| Corto plazo | Ventana de turnos y resumen rodante | Base de datos relacional | Directa por conversación |
| Largo plazo | Preferencias, alias, hechos y resúmenes | Base relacional como fuente de verdad; índice vectorial como apoyo | Similitud semántica con filtro obligatorio por usuario |

La memoria de largo plazo no almacena valores de registros de negocio: solo lo declarado por el usuario.

## 3.2.5 Integración entre componentes

Los dos componentes comparten la **misma capa semántica de acceso a datos**: resolución de formulario, resolución de campo por etiqueta o por significado, interpretación de tipos y formateo de valores. La diferencia es el modo de acceso:

| Componente | Modo de acceso | Herramientas utilizadas |
|---|---|---|
| A | Lectura dirigida y escritura controlada en la transición de estado | Lectura de comprobante, validación CPE, actualización condicionada |
| B | Lectura analítica | Conteos, agrupaciones, extremos, operaciones entre campos, checklist |

```mermaid
flowchart LR
    subgraph COMPA["Componente A"]
        OA["Orquestador de registro"]
        TA["Herramientas de validación"]
    end
    subgraph COMPB["Componente B"]
        OB["Agente conversacional"]
        TB["Herramientas analíticas"]
    end
    subgraph COMUN["Capa semántica compartida"]
        CAT["Catálogo de formularios y campos"]
        TIP["Intérprete de tipos y formateo"]
        ALC["Control de alcance"]
    end
    OA --> TA
    OB --> TB
    TA --> CAT
    TA --> TIP
    TA --> ALC
    TB --> CAT
    TB --> TIP
    TB --> ALC
```

## 3.2.6 Modelo de datos

| Entidad | Propósito | Campos relevantes |
|---|---|---|
| `formitem` | Expediente del comprobante | `id`, `cod_form`, `correlativo`, `estado`, `validacion_pendiente`, `comentario_validacion`, `veredicto_cpe`, `creado_en`, `actualizado_en` |
| `validacion_cpe` | Veredicto oficial por comprobante | `id`, `id_formitem`, `clave_idempotencia` (único), `veredicto`, `codigo`, `estado_contribuyente`, `respuesta_cruda`, `consultado_en`, `intentos`, `origen` |
| `intento_registro` | Evidencia de comprobantes no admitidos | `id`, `huella_documento`, `ruc_emisor`, `tipo`, `serie`, `numero`, `veredicto`, `motivos`, `respuesta_cruda`, `consultado_en`, `creado_en` |
| `auditoria_herramienta` | Trazabilidad de invocaciones | `id`, `username`, `herramienta`, `parametros`, `resultado`, `duracion_ms`, `origen`, `creado_en` |
| `conversacion` / `mensaje` | Estado del diálogo | `id`, `username`, `formulario`, `resumen`, `creado_en` |
| `memoria_usuario` | Memoria de largo plazo | `id`, `username`, `tipo`, `texto`, `importancia`, `expira_en` |

**Regla de integridad:** `validacion_cpe.clave_idempotencia` es único, lo que impide generar dos veredictos oficiales para el mismo comprobante.

## 3.2.7 Seguridad y control de alcance

| Control | Implementación |
|---|---|
| Autenticación | Validación de JWT emitido por el sistema anfitrión, incluyendo la verificación explícita de la firma |
| Habilitación | Verificación del indicador de uso del asistente en la relación usuario-formulario |
| Alcance de datos | Delegación en la función de consulta del sistema anfitrión, que aplica la regla por registro |
| Filtro por usuario en el índice | Construcción obligatoria del filtro en un único módulo; toda consulta lo incluye |
| Aislamiento de instrucciones | Memoria y contexto se delimitan y rotulan como datos |
| Mínimo privilegio | El perfil de validación expone solo dos herramientas; el perfil de consulta, ninguna de escritura |
| Credenciales del servicio externo | Custodiadas en el adaptador; inaccesibles para el modelo |
| Registro de secretos | Prohibición de exponer valores sensibles en mensajes, bitácoras y respuestas |

## 3.2.8 Observabilidad y auditoría

| Señal | Uso |
|---|---|
| Turnos y tokens por conversación | Coste y comportamiento del modelo |
| Latencia por herramienta | Detección de degradación en SQL y en el servicio externo |
| Veredictos por día y por causa | Indicador de calidad del proceso y de disponibilidad del servicio externo |
| Invocaciones bloqueadas y reintentos | Seguimiento de la política de indisponibilidad |
| Valoraciones del usuario | Calidad percibida |
| Transiciones de estado | Trazabilidad ante auditoría |

## 3.2.9 Despliegue y operación

| Componente | Despliegue |
|---|---|
| Servicio del asistente | Contenedor con la API y el ejecutor de agente |
| Base de datos de estado | Contenedor con volumen persistente |
| Índice vectorial | Contenedor con volumen persistente; opcional para el funcionamiento |
| Integración con el portal | Llamadas REST desde el cliente Angular con transmisión de eventos |
| Configuración | Variables de entorno para credenciales, límites y umbrales |

El servicio se despliega sin estado, de modo que puede escalarse horizontalmente; el estado reside exclusivamente en las bases de datos.

## 3.2.10 Decisiones de diseño y alternativas descartadas

| Código | Decisión | Alternativa descartada | Motivo |
|---|---|---|---|
| D-01 | Validación automática con herramienta invocada por el agente | Botón manual de consulta al servicio | El botón permite registrar comprobantes no válidos y traslada el error a etapas tardías |
| D-02 | Veredicto de tres valores | Veredicto binario | La indisponibilidad del servicio es un caso real y no equivale a no conformidad |
| D-03 | No persistencia del comprobante no conforme | Persistir con estado rechazado | Mantiene limpio el expediente y evita que el error consuma revisiones humanas |
| D-04 | Registro condicionado con validación pendiente | Bloqueo total ante indisponibilidad | Preserva la operación sin comprometer la integridad, al diferir el control |
| D-05 | Invariante de contabilización en la base de datos | Regla en la interfaz o en el prompt | La garantía no puede depender de una decisión probabilística |
| D-06 | Parámetros de validación desde el formulario | Parámetros generados por el modelo | Evita validar un comprobante distinto al registrado |
| D-07 | Agente único con perfiles de capacidad | Arquitectura multiagente | El dominio es homogéneo y la coordinación añadiría coste y modos de fallo |
| D-08 | Recuperación semántica sobre memoria y catálogo | Recuperación sobre corpus documental | No existe corpus documental y los datos de negocio exigen determinismo |
| D-09 | SQL fijo y parametrizado | Generación libre de consultas | Elimina el riesgo de consultas no autorizadas y garantiza auditabilidad |
| D-10 | Desarrollo a medida | Plataforma de bajo código | Los requisitos de control de alcance, auditoría y evaluación exceden la capacidad de expresión de esas plataformas |
| D-11 | Índice vectorial opcional con degradación | Índice vectorial obligatorio | La consulta debe operar aunque el índice no esté disponible |
| D-12 | Pre-contabilizado como estado único intermedio | Mantener recibido y pre-aprobado | Un solo vocabulario de estados evita ambigüedad en la trazabilidad |

## 3.2.11 Contratos de interfaz

| Servicio | Método | Entrada | Salida |
|---|---|---|---|
| Registro de comprobante | POST | Identificador de formulario, datos generales, referencias de adjuntos, token | Correlativo, estado, veredicto y motivos |
| Consulta de validación | GET | Correlativo | Veredicto, código, estado del contribuyente, marca temporal |
| Contabilización | POST | Correlativo, token | Estado resultante o conflicto con causa |
| Conversación | POST | Mensaje, identificador de conversación, formulario activo, token | Respuesta, artefactos y eventos de progreso |
| Memoria | GET / DELETE | Token, identificador de entrada | Entradas de memoria del usuario |
| Contexto de formulario | GET / POST / PATCH / DELETE | Token de administrador, formulario, término o regla | Entrada de contexto e historial |
| Valoración | POST | Identificador de mensaje, valoración, comentario | Confirmación |

Todos los servicios rechazan campos desconocidos en el cuerpo de la petición, de modo que el cliente no puede ampliar su alcance declarando formularios o identidades adicionales.

---

# FASE 4. Construcción e implementación

La construcción se ejecuta de forma **iterativa e incremental**, con entregas verticales funcionales y con verificación automática en cada cambio. El orden no es arbitrario: el componente B se construye primero porque aporta la infraestructura que el componente A reutiliza —capa semántica, registro de herramientas, control de alcance, auditoría y ejecutor de agente—, de modo que el componente A se implementa sobre componentes ya verificados y no sobre supuestos.

## 4.1 Estrategia de construcción

| Principio | Aplicación |
|---|---|
| Incremento vertical | Cada incremento atraviesa interfaz, servicio, herramienta y persistencia, y queda utilizable al cierre |
| Verificación por tarea | Ninguna tarea se considera terminada si el análisis estático, el tipado y las pruebas no están en verde |
| Tronco único | Los cambios se integran de forma continua; no se mantienen ramas de larga duración |
| Especificación primero | Si la implementación contradice la especificación, se corrige la especificación y se registra la decisión antes de modificar el código |
| Reproducibilidad | Todo el sistema se levanta con contenedores y una configuración declarada |
| Trazabilidad | Cada requisito tiene al menos una prueba automatizada que lo verifica |

**Secuencia de construcción entre componentes**

```mermaid
flowchart LR
    B1["B · Capa semántica<br/>y catálogo"] --> B2["B · Herramientas<br/>de datos"]
    B2 --> B3["B · Ejecutor de agente<br/>y perfiles de capacidad"]
    B3 --> B4["B · Estado, memoria<br/>y auditoría"]
    B4 --> A1["A · Modelo de datos<br/>y migraciones"]
    A1 --> A2["A · Adaptador CPE<br/>y doble de pruebas"]
    A2 --> A3["A · Herramienta<br/>validar_cpe"]
    A3 --> A4["A · Orquestador<br/>de registro"]
    A4 --> A5["A · Invariante<br/>de contabilización"]
    A5 --> A6["A · Reintentos<br/>y vencimiento"]
    A6 --> A7["A · Notificaciones<br/>y trazabilidad"]
```

El componente A consume el ejecutor de agente construido en B, sin duplicar lógica de invocación, validación de parámetros ni auditoría.

## 4.2 Stack tecnológico

| Capa | Tecnología | Versión o criterio |
|---|---|---|
| Lenguaje | Python | ≥ 3.11 |
| Servicio HTTP | FastAPI + Uvicorn | Con soporte de transmisión por eventos |
| Validación de datos | Pydantic v2 + configuración por entorno | Esquemas estrictos, rechazo de campos desconocidos |
| Acceso a SQL Server | SQLAlchemy 2 (Core) + controlador ODBC | Conexión de solo lectura |
| Estado y auditoría | PostgreSQL + SQLAlchemy asíncrono | Transacciones y restricciones de integridad |
| Migraciones | Alembic | Versionado del esquema |
| Autenticación | Validación explícita de JWT | Verificación de firma, emisor y audiencia |
| Registro estructurado | Structlog | Eventos con contexto de usuario y de herramienta |
| Resiliencia | Tenacity | Reintentos con retroceso exponencial |
| Coincidencia difusa | RapidFuzz | Resolución de etiquetas de campo |
| Límite de peticiones | Middleware de cuota | Protección por usuario y por ruta |
| Índice vectorial | Cliente Qdrant | Opcional, con degradación |
| Modelo de lenguaje | SDK de Azure OpenAI | Invocación con herramientas |
| Presentación | Angular | Widget embebido en el portal |
| Contenedores | Docker sobre Alpine + Compose | Imagen única de servicio |
| Calidad | Ruff, Mypy en modo estricto, Pytest, cobertura | Verificación previa a la integración |

## 4.3 Fases internas de construcción

La construcción del producto se organizó en once fases internas, cada una con criterio de salida verificable.

| Fase | Denominación | Duración | Entregable principal |
|---|---|---|---|
| 0 | Preparación | 0.5 d | Estructura del proyecto, dependencias y configuración de calidad |
| 1 | Acceso a datos y catálogo | 1–2 d | Funciones de consulta verificadas contra el entorno real |
| 2 | Acceso al asistente y seguridad | 0.5 d | Validación de identidad y habilitación |
| 3 | Herramientas y agente | 2–3 d | Registro de herramientas y bucle de razonamiento y acción |
| 4 | API, memoria y persistencia | 3–4 d | Endpoint de conversación, estado y memoria jerárquica |
| 5 | Contenedores y despliegue | 1–2 d | Imagen, composición y operación |
| 6 | Catálogo semántico | 2 d | Búsqueda de campo por significado con barrera de visibilidad |
| 7 | Calidad y observabilidad | 1–2 d | Detección de respuestas no sustentadas y métricas |
| 8 | Integración y salida a producción | 1–2 d | Guion de piloto y manual de operación |
| 9 | Herramientas avanzadas | 3–5 d | Gráficos y exportación |
| 10 | Contexto de negocio por formulario | 3–4 d | Términos y reglas administrables por formulario |

## 4.4 Construcción del componente B · Asistente conversacional

### 4.4.1 Estructura de módulos

| Directorio | Responsabilidad |
|---|---|
| `app/agent/` | Ejecutor del bucle, composición del contexto y prompt del sistema |
| `app/tools/` | Registro de herramientas, contrato base y herramientas de datos, memoria y gráficos |
| `app/catalog/` | Resolución de formularios y campos, interpretación de tipos, catálogo semántico y precarga |
| `app/db/` | Repositorios de registros, conversaciones, memoria, contexto y auditoría |
| `app/memory/` | Memoria de corto plazo, resumen rodante, extracción y mantenimiento |
| `app/vector/` | Índice vectorial de memoria y de catálogo, con filtro obligatorio por usuario |
| `app/api/` | Endpoints de conversación, memoria, artefactos, feedback, administración y salud |
| `app/core/` | Autenticación, límites, cuotas, calidad de respuesta, errores y registro |
| `app/security/` | Utilidades de verificación de identidad y de alcance |

### 4.4.2 Herramientas construidas

| Grupo | Cantidad | Herramientas |
|---|---|---|
| Catálogo | 1 | Resolución de campo por etiqueta, nombre o significado |
| Datos de cabecera | 5 | Valor de campo, conteo por valor, conteo por estado, estado de registro, listado de registros |
| Datos de detalle | 7 | Detalle de registro, contenido de registro, conteo por campo, extremo numérico, agrupación, listado por campo, cálculo entre campos |
| Checklist | 1 | Conteo por resultado y por sección |
| Agregación | 1 | Suma, promedio, mínimo y máximo con filtros |
| Memoria | 2 | Recordar y olvidar |
| Gráficos | 1 | Construcción del objeto de gráfico a partir de resultados del mismo turno |

Además, la exportación de resultados se especifica como herramienta del mismo registro, con entrega mediante artefactos descargables.

**Contrato común de toda herramienta:** declaración de capacidad, validación de parámetros con esquema, prohibición de recibir identidad o consultas libres, respeto del límite de filas, registro automático de auditoría y devolución de resultados mediante el objeto de resultado con artefactos opcionales.

### 4.4.3 Decisiones de implementación verificadas

| Decisión | Implementación |
|---|---|
| El modelo no escribe consultas | Toda herramienta ejecuta sentencias fijas y parametrizadas |
| Límite de filas | Tope duro de 200 filas por resultado |
| Tiempo límite de consulta | 15 s por sentencia |
| Límite de iteraciones | 8 vueltas por turno, con respuesta de reserva al agotarse |
| Bloque normativo único | Se lee del documento de diccionario de datos al arrancar, con caché; si falta, el servicio no se declara listo |
| Catálogo semántico acotado | El índice puede reordenar y cubrir huecos, pero nunca añadir campos fuera del alcance del usuario |
| Degradación | Sin índice vectorial se usa coincidencia léxica por trigramas; la conversación continúa |
| Registro condicionado por precio | La memoria se extrae al cierre de la sesión y no en cada turno |

### 4.4.4 Verificación del componente B

| Nivel | Alcance |
|---|---|
| Unitarias | Normalización, interpretación de tipos, formateo, reglas de alcance, herramientas aisladas |
| Integración | Consultas contra el entorno de datos con datos propios y acotados por usuario |
| Seguridad | Aislamiento entre usuarios, respeto del alcance por formulario, ausencia de fuga de instrucciones |
| Golden set | 52 casos con resultado esperado, incluyendo ambigüedad de campo, ausencia de datos y rechazo por alcance |

## 4.5 Construcción del componente A · Validación y pre-contabilización

### 4.5.1 Módulos a construir

| Ruta | Responsabilidad |
|---|---|
| `app/validation/estados.py` | Enumeración de estados y veredictos; tabla de transiciones permitidas |
| `app/validation/parametros.py` | Construcción y validación de los parámetros de la validación desde el formulario |
| `app/validation/orquestador.py` | Caso de uso de registro: completitud, duplicidad, invocación, decisión y persistencia |
| `app/validation/invariante.py` | Verificación previa a la contabilización, complementaria a la restricción en base de datos |
| `app/validation/reintentos.py` | Programación, ejecución y vencimiento de reintentos de validación |
| `app/integrations/sunat/puerto.py` | Interfaz del servicio de validación CPE |
| `app/integrations/sunat/cliente.py` | Adaptador HTTP con tiempo límite, reintentos y normalización |
| `app/integrations/sunat/doble.py` | Implementación determinista para pruebas y desarrollo |
| `app/tools/validation/validar_cpe.py` | Herramienta expuesta al perfil de capacidad `validacion` |
| `app/db/validacion_repo.py` | Persistencia de veredictos y consulta por clave de idempotencia |
| `app/db/intento_repo.py` | Registro de intentos no admitidos |
| `app/db/auditoria_repo.py` | Ampliación para auditoría de invocaciones de validación |
| `app/api/validacion.py` | Endpoints de registro, consulta de veredicto y contabilización |

### 4.5.2 Orden de construcción

| Incremento | Contenido | Verificación |
|---|---|---|
| I1 | Tablas, restricciones y migración | Migración aplicada y revertida sin error |
| I2 | Puerto y adaptador con doble de pruebas | Pruebas de contrato con respuestas grabadas |
| I3 | Herramienta `validar_cpe` y registro en el perfil | Invocación correcta y validación de parámetros |
| I4 | Orquestador con los tres veredictos | Pruebas de integración de los tres caminos |
| I5 | Persistencia condicionada e invariante | Prueba de bloqueo de contabilización |
| I6 | Reintentos, bloqueo y vencimiento | Prueba con servicio simulado no disponible |
| I7 | Notificaciones y consulta de trazabilidad | Prueba de mensaje con campo afectado |

### 4.5.3 Adaptador del servicio CPE

El acceso al servicio externo se implementa como **puerto con dos adaptadores**: el cliente real y un doble determinista. La inyección se realiza por configuración, de modo que:

- las pruebas automatizadas nunca dependen de la red externa;
- el entorno de desarrollo reproduce los tres veredictos sin consumir el servicio;
- el cambio de proveedor o de versión del servicio no afecta al orquestador.

| Aspecto | Implementación |
|---|---|
| Tiempo límite | 5 s por intento |
| Reintentos | 3 con retroceso exponencial |
| Normalización | Código del servicio a veredicto de dominio |
| Respuesta cruda | Se conserva íntegra para auditoría |
| Credenciales | Custodiadas en el adaptador, fuera del alcance del modelo |
| Idempotencia | Clave derivada de emisor, tipo, serie y número |

**Tabla de normalización**

| Respuesta del servicio | Veredicto de dominio |
|---|---|
| Comprobante aceptado y contribuyente activo | `CONFORME` |
| Comprobante rechazado, no habido o contribuyente no activo | `NO_CONFORME` |
| Error del servicio, tiempo agotado o respuesta no interpretable | `INDETERMINADO` |
| Respuesta con forma desconocida | `INDETERMINADO` y alerta de formato |

### 4.5.4 Reintentos y vencimiento

| Parámetro | Valor |
|---|---|
| Ventana de validez del veredicto | 24 h por clave de idempotencia |
| Programación de reintentos | 5, 30 y 120 minutos |
| Resultado de reintento conforme | Retira la marca y deja el ítem apto |
| Resultado de reintento no conforme | Transición a `BLOQUEADO` y notificación |
| Vencimiento sin resolución | Transición a `BLOQUEADO` y aviso al área |

### 4.5.5 Estados y transiciones implementadas

`BLOQUEADO` se incorpora como **estado propio** y no como atributo, con el fin de que sea visible en la bandeja de revisión y de que su tratamiento sea explícito en la auditoría.

| Estado origen | Estado destino | Condición |
|---|---|---|
| `EN_VALIDACION` | `PRE-CONTABILIZADO` | Veredicto conforme |
| `EN_VALIDACION` | `PRE-CONTABILIZADO` con marca pendiente | Veredicto indeterminado |
| `EN_VALIDACION` | *sin persistencia* | Veredicto no conforme |
| `PRE-CONTABILIZADO` pendiente | `PRE-CONTABILIZADO` | Reintento conforme |
| `PRE-CONTABILIZADO` pendiente | `BLOQUEADO` | Reintento no conforme |
| `PRE-CONTABILIZADO` pendiente | `BLOQUEADO` | Vencimiento de la ventana |
| `PRE-CONTABILIZADO` | `CONTABILIZADO` | Invariante verificado |
| `PRE-CONTABILIZADO` | `RECHAZADO` | Decisión del Contabilizador |
| `BLOQUEADO` | `RECHAZADO` | Decisión del Contabilizador |

Las transiciones se implementan como una tabla explícita en `app/validation/estados.py` y se contrastan en la capa de persistencia mediante actualización condicionada, de modo que una transición no declarada no puede ejecutarse aunque la solicitud la intente.

### 4.5.6 Pruebas del componente A

| Tipo | Casos |
|---|---|
| Unitaria | Cálculo de la clave de idempotencia; normalización de los cuatro códigos de respuesta; validación de RUC, fecha e importe; tabla de transiciones |
| Contrato | Respuestas grabadas del servicio para los tres veredictos, incluido error de servicio y formato desconocido |
| Integración | Registro conforme persiste en `PRE-CONTABILIZADO`; no conforme no persiste ítem y registra intento; indeterminado persiste con marca |
| Concurrencia | Dos solicitudes simultáneas con la misma clave producen un único veredicto oficial |
| Invariante | Contabilizar un ítem con marca pendiente devuelve conflicto; contabilizar con veredicto conforme procede |
| Reintentos | Secuencia indeterminado → conforme y secuencia indeterminado → no conforme → `BLOQUEADO` |
| Seguridad | Parámetros tomados del formulario; usuario sin habilitación rechazado; imposibilidad de declarar identidad o alcance en el cuerpo |
| Inyección | Contenido malicioso en un campo del comprobante no altera el comportamiento del agente |

## 4.6 Modelo de datos y migraciones

| Tabla | Restricciones principales |
|---|---|
| `formitem` | Estado restringido al conjunto de estados declarados; coherencia entre estado y veredicto |
| `validacion_cpe` | Clave de idempotencia única; veredicto restringido; referencia al ítem |
| `intento_registro` | Huella del documento indexada; veredicto y motivos obligatorios |
| `auditoria_herramienta` | Índices por usuario, herramienta y fecha |
| `reintento_validacion` | Índice por estado y por fecha programada |

Las migraciones se versionan y se aplican de forma reproducible, con posibilidad de reversión. La restricción del invariante se implementa en la base de datos y se contrasta en el servicio, de modo que ninguna ruta de escritura pueda eludirla.

## 4.7 Estrategia de pruebas

```mermaid
flowchart TB
    G["Golden set y conjunto de validación<br/>52 + 60 casos"] --> I["Integración<br/>servicios y base de datos"]
    I --> C["Contrato<br/>adaptador CPE con doble"]
    C --> U["Unitarias<br/>reglas, tipos, transiciones"]
```

| Nivel | Objetivo | Herramientas | Criterio |
|---|---|---|---|
| Unitarias | Reglas puras y normalizaciones | Pytest | Cobertura de ramas en módulos de dominio |
| Contrato | Comportamiento del adaptador externo | Doble con respuestas grabadas | Los tres veredictos y dos fallos cubiertos |
| Integración | Persistencia, alcance y transiciones | Pytest con servicios en contenedores | Cero dependencia de red externa |
| Seguridad | Aislamiento y control de alcance | Pytest con usuarios de distinto perfil | Ningún acceso cruzado posible |
| Golden set | Exactitud de respuestas del componente B | Ejecución programada | Umbral definido de acierto |
| Conjunto de validación | Exactitud del componente A | Casos etiquetados de comprobantes históricos | Cero no conformes persistidos |

**Composición del conjunto de validación:** 30 comprobantes conformes, 20 no conformes distribuidos por causa (comprobante rechazado, contribuyente no activo, datos inconsistentes) y 10 casos de indisponibilidad simulada.

## 4.8 Integración continua

| Etapa | Comando | Criterio de éxito |
|---|---|---|
| Análisis estático | `ruff check` y verificación de formato | Sin hallazgos |
| Tipado | `mypy` en modo estricto | Sin errores |
| Pruebas unitarias | `pytest` del conjunto unitario | 100 % en verde |
| Pruebas de integración | `pytest` del conjunto de integración | 100 % en verde |
| Cobertura | Informe de cobertura | Umbral mínimo en módulos nuevos |
| Construcción de imagen | Construcción del contenedor | Imagen generada sin errores |
| Verificación de salud | Comprobación de los endpoints de salud y preparación | Respuesta correcta |

La verificación de preparación exige la base de datos de negocio, la base de estado y la configuración del modelo; el índice vectorial se informa sin bloquear el arranque, coherente con la política de degradación.

## 4.9 Contenerización y configuración

| Elemento | Definición |
|---|---|
| Imagen del servicio | Base Alpine con dependencias del sistema para el controlador de base de datos |
| Composición | Servicio del asistente, base de estado e índice vectorial, con volúmenes persistentes |
| Configuración | Variables de entorno para credenciales, tiempos límite, umbrales y ventanas de validez |
| Red | Servicio interno entre contenedores; exposición únicamente del servicio del asistente |
| Transmisión | Configuración del proxy sin almacenamiento intermedio para la respuesta por eventos |
| Salud | Comprobación de vida independiente de dependencias y comprobación de preparación con dependencias |

## 4.10 Criterios de salida de la fase

| Criterio | Evidencia |
|---|---|
| Los tres caminos del componente A operan según especificación | Pruebas de integración de conformidad, no conformidad e indeterminación |
| El invariante no puede eludirse | Prueba que intenta contabilizar con validación pendiente y falla |
| `BLOQUEADO` es alcanzable y auditable | Pruebas de reintento y de vencimiento |
| El componente B responde el golden set | Informe de ejecución del conjunto de casos |
| La suite se ejecuta sin red externa | Ejecución en integración continua |
| El sistema se levanta de forma reproducible | Composición completa en un entorno limpio |

## 4.11 Riesgos técnicos y mitigaciones

| Riesgo | Mitigación implementada |
|---|---|
| Latencia del servicio externo | Tiempo límite por intento y veredicto indeterminado con registro condicionado |
| Respuesta no interpretable | Normalización conservadora a indeterminado y alerta de formato |
| Duplicidad concurrente | Clave de idempotencia única y control de concurrencia por clave |
| Inyección de instrucciones en datos del comprobante | Tratamiento de todo valor como dato, no como instrucción |
| Indisponibilidad del índice vectorial | Degradación a búsqueda léxica |
| Agotamiento de iteraciones del agente | Respuesta de reserva y registro del motivo |
| Consumo descontrolado de tokens | Límite de iteraciones, recorte de historial y presupuesto de contexto |
| Divergencia entre especificación y código | Corrección de la especificación y registro de la decisión antes del cambio |

## 4.12 Trazabilidad de la construcción

| Requisito | Componente | Módulo o herramienta | Prueba |
|---|---|---|---|
| RF-01, RF-09 | B | Ejecutor de agente y herramientas de datos | Unitarias e integración |
| RF-02 | A | Lectura del comprobante registrado | Integración |
| RF-03 | A | Herramienta `validar_cpe` y adaptador | Contrato |
| RF-04 | A | Normalización y orquestador | Unitaria e integración |
| RF-05 | A | Intento de registro | Integración |
| RF-06 | A | Registro condicionado y reintentos | Integración |
| RF-07 | A | Mensaje de no admisión | Integración |
| RF-08 | A | Invariante de contabilización | Integración |
| RF-10 | B | Herramienta de gráficos y exportación | Integración |
| RF-11 | B | Memoria de largo plazo | Unitaria e integración |
| RF-12 | B | Administración de contexto | Integración |
| RF-13 | B | Registro de valoración | Unitaria |
| RNF-06 | Ambos | Autenticación y control de alcance | Seguridad |
| RNF-07 | Ambos | Auditoría de invocaciones | Integración |

> **Nota de alcance documental.** El componente B se documenta conforme a su implementación verificada en el repositorio. El componente A se documenta conforme a su especificación de construcción, con los módulos, contratos y pruebas definidos en esta fase.

---

# FASE 5. Despliegue y demostración

Objetivo: poner el sistema en operación controlada con usuarios de negocio y recoger la evidencia que sustenta la evaluación.

## 5.1 Entornos

| Entorno | Propósito | Datos | Acceso |
|---|---|---|---|
| Desarrollo | Construcción y pruebas locales | Sintéticos y de prueba | Equipo de desarrollo |
| Integración | Verificación automatizada | Propios y acotados por usuario | Integración continua |
| Demostración | Piloto con usuarios reales | Reales, de solo lectura | Usuarios habilitados + soporte |

La configuración se provee por variables de entorno; ningún secreto reside en el repositorio ni en la imagen.

## 5.2 Artefactos de despliegue

| Artefacto | Contenido |
|---|---|
| Imagen del servicio | API, ejecutor de agente, herramientas y migraciones |
| Composición | Servicio, base de estado e índice vectorial con volúmenes persistentes |
| Migraciones | Esquema versionado y reversible |
| Configuración | Plantilla de variables por entorno |
| Manual de operación | Despliegue, reversión, rotación de credenciales y alertas |

## 5.3 Procedimiento de despliegue

1. Verificar que la rama integrada tiene análisis estático, tipado y pruebas en verde.
2. Construir y etiquetar la imagen con la versión de la entrega.
3. Aplicar migraciones y comprobar su reversibilidad.
4. Levantar los servicios y verificar la comprobación de vida.
5. Verificar la comprobación de preparación: base de negocio, base de estado y modelo configurado. El índice vectorial se informa sin bloquear.
6. Ejecutar una consulta de humo contra un registro conocido.
7. Registrar la versión desplegada y el responsable en el historial de cambios.

## 5.4 Reversión

| Escenario | Acción |
|---|---|
| Error funcional tras el despliegue | Restaurar la imagen anterior |
| Migración con efecto no deseado | Ejecutar la migración inversa y verificar el esquema |
| Indisponibilidad del servicio externo | No se revierte: el sistema opera en modo condicionado |
| Indisponibilidad del índice vectorial | No se revierte: la consulta degrada a búsqueda léxica |

## 5.5 Diseño del piloto

| Elemento | Definición |
|---|---|
| Población | Usuarios habilitados en el portal (4 registros activos al inicio) |
| Muestra inicial | 2 usuarios: uno de perfil amplio (supervisión) y uno de perfil restringido (consulta) |
| Ampliación | A los 4 usuarios cuando el primer par complete dos días sin incidencias |
| Duración | 2 semanas: 1 semana de operación y 1 de ampliación y cierre |
| Unidad de análisis | Turno de conversación y comprobante registrado |
| Criterio de inclusión | Usuario activo con habilitación de asistente en al menos un formulario |
| Criterio de exclusión | Usuario sin habilitación o con incidencias de acceso no resueltas |

**Protocolo por usuario**

| Momento | Actividad |
|---|---|
| Día 0 | Sesión de 15 min: alcance, límites y canal de incidencias |
| Días 1–5 | Uso libre con sus propias preguntas y sus propios datos |
| Diario | Valoración de respuestas mediante el control de retroalimentación |
| Semanal | Informe automático de calidad y revisión de incidencias |

**Regla operativa declarada al usuario:** el asistente no sustituye la consulta oficial del registro; durante el piloto toda respuesta se contrasta con la pantalla del formulario.

## 5.6 Operación durante el piloto

| Actividad | Frecuencia | Responsable |
|---|---|---|
| Revisión de latencia y errores | Diaria | Soporte técnico |
| Revisión de incidencias reportadas | Diaria | Coordinador del piloto |
| Informe de calidad por periodo | Semanal | Coordinador |
| Control de consumo y coste | Semanal | Responsable técnico |
| Decisión de ampliación o detención | Al cierre de cada semana | Coordinador y patrocinador |

**Criterios de detención anticipada:** fallo de aislamiento entre usuarios, respuesta con cifras no sustentadas, indisponibilidad prolongada del servicio o imposibilidad de revertir.

## 5.7 Evidencia recolectada

| Evidencia | Fuente | Frecuencia | Uso |
|---|---|---|---|
| Registro de turnos y herramientas | Auditoría del sistema | Continua | Evaluación técnica |
| Valoraciones de usuario | Control de retroalimentación | Por respuesta | Satisfacción |
| Casos del golden set | Ejecución automatizada | Por versión | Exactitud |
| Incidencias | Registro del coordinador | Diaria | Análisis cualitativo |
| Consumo y latencia | Telemetría | Continua | Eficiencia |
| Transiciones de estado | Auditoría del componente A | Continua | Integridad |

## 5.8 Criterios de salida

1. Sistema operando con usuarios reales durante el periodo definido.
2. Evidencia completa de las seis fuentes anteriores.
3. Incidencias críticas cerradas o con causa identificada.
4. Versión desplegada y reversión verificadas.

---

# FASE 6. Evaluación técnica y validación con usuarios

## 6.1 Diseño de la evaluación

| Dimensión | Pregunta | Instrumento | Momento |
|---|---|---|---|
| Exactitud | ¿Responde correctamente? | Golden set (52 casos) | Por versión |
| Anclaje | ¿Toda cifra proviene de una herramienta? | Verificación automática de respuesta | Por versión |
| Integridad | ¿Se registra algo no conforme? | Conjunto de validación (60 casos) | Por versión |
| Eficiencia | ¿Cumple latencia y coste? | Telemetría | Continuo |
| Seguridad | ¿Respeta el alcance? | Pruebas de aislamiento y revisión de auditoría | Por versión |
| Utilidad percibida | ¿Le sirve al usuario? | Cuestionario y entrevista | Cierre del piloto |

## 6.2 Evaluación técnica del componente B

| Métrica | Definición operativa | Umbral |
|---|---|---|
| Exactitud de respuesta | Casos del golden set con resultado correcto / total | ≥ 90 % |
| Anclaje | Respuestas con cifras trazables a una herramienta / total | 100 % |
| Rechazo correcto de fuera de alcance | Casos de tema ajeno rechazados / total | 100 % |
| Latencia p95 | Percentil 95 del tiempo de respuesta | ≤ 8 s |
| Latencia de herramienta SQL p95 | Percentil 95 por consulta | ≤ 3 s |
| Tasa de error del servicio | Respuestas 5xx / total de peticiones | < 1 % |
| Coste medio por consulta | Tokens de entrada y salida × tarifa | Según presupuesto |
| Degradación | Consultas resueltas con índice vectorial inactivo / total | ≥ 95 % |

## 6.3 Evaluación técnica del componente A

| Métrica | Definición operativa | Umbral |
|---|---|---|
| **Falsos conformes** | Comprobantes marcados conformes que la revisión humana determina inválidos | **0** |
| Detección de no conformes | No conformes rechazados / no conformes reales | 100 % |
| Persistencias indebidas | Ítems no conformes persistidos | 0 |
| Cobertura del invariante | Contabilizaciones sin veredicto conforme ejecutadas | 0 |
| Tasa de indeterminados | Validaciones indeterminadas / total | < 5 % |
| Latencia de validación p95 | Tiempo desde la confirmación hasta el veredicto | ≤ 6 s |
| Efectividad de reintentos | Ítems pendientes resueltos dentro de la ventana de 24 h | ≥ 95 % |
| Bloqueos correctos | Ítems bloqueados que efectivamente eran inválidos | 100 % |

Se distingue **falso conforme** (riesgo financiero, tolerancia nula) de **falso bloqueo** (fricción operativa, tolerancia medida): la evaluación prioriza el primero.

## 6.4 Validación con usuarios

| Dimensión | Ítems | Escala |
|---|---|---|
| Utilidad percibida | 4 | Likert 1–5 |
| Facilidad de uso | 4 | Likert 1–5 |
| Confianza en la respuesta | 4 | Likert 1–5 |
| Intención de uso | 4 | Likert 1–5 |

| Instrumento complementario | Contenido |
|---|---|
| Entrevista semiestructurada | 6 preguntas sobre utilidad, confianza, motivos de no uso y mejoras |
| Valoración por respuesta | Registro binario con comentario opcional |
| Observación de sesión | Incidencias de uso y tiempo hasta la primera consulta útil |

**Umbral de aceptación:** media ≥ 4.0 en utilidad e intención de uso; ≥ 3.5 en facilidad y confianza.

## 6.5 Comparación antes y después

| Indicador | Línea base (F1) | Resultado (F6) | Variación |
|---|---|---|---|
| Tiempo medio de consulta de un registro | Medido | Medido | − % |
| Tiempo medio de revisión del Aprobador | Medido | Medido | − % |
| Tiempo medio de validación del Contabilizador | Medido | Medido | − % |
| % de comprobantes con error tributario detectado tarde | Medido | Medido | − % |
| Tiempo total de ciclo | Medido | Medido | − % |

La comparación se reporta con la diferencia absoluta y relativa, y se interpreta únicamente sobre los indicadores medidos en F1; los no medidos se declaran como limitación.

## 6.6 Amenazas a la validez

| Tipo | Amenaza | Control |
|---|---|---|
| Interna | Golden set diseñado por el mismo equipo | Casos derivados de preguntas reales del piloto |
| Interna | Instrumento de valoración subjetivo | Combinación con métricas objetivas de telemetría |
| Externa | Muestra reducida y una sola organización | Declaración explícita de no generalización |
| Constructo | La valoración binaria como proxy de satisfacción | Contraste con cuestionario y entrevista |
| Conclusión | Efecto del periodo de adaptación | Semana de estabilización antes de medir |

## 6.7 Criterios de salida

1. Métricas técnicas calculadas y contrastadas con los umbrales.
2. Resultados de validación con usuarios procesados y presentados.
3. Comparación antes/después con las variaciones declaradas.
4. Amenazas a la validez reconocidas y acotadas.
5. Las desviaciones respecto a los umbrales se explican con causa identificada.
