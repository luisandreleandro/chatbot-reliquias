
6.1	Diseño Metodológico científico de la Investigación  
Enfoque
El presente proyecto se enmarca rigurosamente dentro del enfoque cuantitativo, debido a su carácter deductivo, estructurado y orientado a la comprobación empírica de hipótesis[47] . De acuerdo con Hernández, Fernández y Baptista, la investigación cuantitativa representa un conjunto de procesos secuenciales y probatorios en el que se utiliza la recolección de datos basada en la medición numérica y el análisis estadístico para probar hipótesis[48] , medir magnitudes de fenómenos y establecer pautas de comportamiento de manera objetiva. En concordancia, Bernal señala que el enfoque cuantitativo se fundamenta en la medición y en la generalización de resultados a través de la delimitación y operacionalización formal de las variables en indicadores empíricos medibles[48] . De este modo, el estudio se alinea plenamente con dichas bases metodológicas, ya que pretende determinar cuantitativamente la influencia de la variable independiente (Asistente virtual con IA generativa) sobre la variable dependiente (Proceso de cuentas por pagar) a través de indicadores concretos como tiempos de procesamiento, tasas de captura automática, latencia y precisión, sometiendo a prueba una hipótesis causal preconcebida mediante un diseño preexperimental y la aplicación de instrumentos estandarizados evaluados estadísticamente.

Alcance 
El presente estudio se consolida bajo un alcance descriptivo-explicativo, en tanto integra la caracterización sistemática de las variables con la evaluación de relaciones de causa y efecto. Por un lado, de acuerdo con Hernández, Fernández y Bernal [47] [48], el nivel descriptivo busca especificar las propiedades, perfiles y características fundamentales de fenómenos, personas o procesos mediante la medición independiente de sus variables para detallar su comportamiento empírico; lo cual en esta investigación se traduce en el diagnóstico, caracterización y medición cuantitativa de los indicadores clave del estado actual del proceso de cuentas por pagar (tales como tiempos de procesamiento, tasas de error en la captura de comprobantes y niveles de usabilidad) en el portal de proveedores de la Minera Reliquias de Huancavelica[48] . Por otro lado, las investigaciones de alcance explicativo van más allá de la mera descripción, pues están dirigidas a responder a las causas de los eventos y a verificar cuantitativamente el impacto o la relación causa-efecto que ejerce una o más variables sobre otras; principio que fundamenta el alcance culmen de este trabajo, al pretender determinar experimentalmente en qué medida e intensidad la implementación de la solución tecnológica (Asistente virtual con IA generativa) actúa como causa antecedente en la optimización y eficiencia del proceso de cuentas por pagar (efecto consecuente), sometiendo a prueba una hipótesis causal preconcebida mediante un diseño preexperimental de mediciones antes y después.

Método de Investigacion
El presente estudio se enmarca en un método hipotético-deductivo, que constituye la base central de la investigación cuantitativa, caracterizado por someter a examen proposiciones o hipótesis de trabajo y evaluar su efectividad mediante la contrastación empírica con los hechos de la realidad[49] . De acuerdo con Ynoub, el método científico exige que de toda hipótesis general formulada se deriven deductivamente enunciados u observaciones particulares que permitan su verificación empírica en el terreno[49]. En esta misma línea, Morán Delgado y Alvarado Cervantes definen el método analítico-sintético como aquel procedimiento cognoscitivo compuesto que estudia los hechos a partir de la descomposición del objeto de estudio en cada una de sus partes constitutivas para evaluarlas de forma individual[50] , e integra posteriormente dichas partes para estudiarlas de manera holística e integral (síntesis). Por su parte Navarro Asencio et al afirma que el razonamiento hipotético-deductivo, caracteriza a los diseños cuantitativos orientados a la comprobación empírica de hipótesis[51]. Complementariamente, en el ámbito de las ciencias de la computación, Wazlawick sostiene que la investigación aplicada debe fundamentarse en el método empírico, en el cual las herramientas tecnológicas y los artefactos de software se validan objetivamente mediante la recolección sistemática de evidencias cuantitativas y métricas de desempeño, superando la mera apreciación técnica subjetiva[52] . En la presente investigación, el método hipotético-deductivo establece la indagación general al partir de la formulación de una hipótesis sobre la influencia del asistente virtual con inteligencia artificial generativa en la optimización del proceso de cuentas por pagar de la Minera Reliquias de Huancavelica. A partir de dicha hipótesis, se deducen consecuencias observacionales numéricas concretas, tales como la reducción de los tiempos de procesamiento de comprobantes, la disminución en la latencia de respuesta, el incremento en la tasa de captura automática de facturas y la mejora en la percepción de usabilidad, las cuales son verificadas mediante la comparación de los resultados obtenidos en la línea de base operacional (AS-IS, proceso tradicional sin IA) frente al escenario optimizado (TO-BE, proceso con el agente de IA generativa). Operativamente, se emplea el método analítico-sintético en el desarrollo de la solución tecnológica; en primer lugar, se desestructuran y examinan analíticamente las cuatro etapas del proceso de cuentas por pagar (recepción y captura, validación o conciliación, codificación contable, y aprobación y pago) junto con sus flujos de datos e interacciones de usuario, para posteriormente unificarlas e integrarlas en una arquitectura modular basada en Generación Aumentada por Recuperación (RAG), una base de datos vectorial y un modelo de lenguaje en el portal de proveedores (síntesis). Asimismo, bajo los principios del método empírico en computación, la validación del sistema en producción se realiza recolectando cuantitativamente los datos de los 25 usuarios del sistema, mediante cuestionarios estandarizados de usabilidad e indicadores de rendimiento operativo del motor conversacional.

Técnicas e Instrumentos de la Investigación 
Para la recolección sistemática y rigurosa de los datos requeridos por el diseño preexperimental, se implementarán dos técnicas fundamentales, la observación estructurada y la encuesta, cada una articulada de manera directa con instrumentos estandarizados diseñados para la contrastación cuantitativa de las variables e hipótesis del estudio[47] .



FASE 1. Diagnóstico y análisis de la situación actual
Descripción del proceso AS IS
El macroproceso actual de "Gestión de Cuentas por Pagar”, cuyo diagrama de flujo se detalla en el Anexo 9, se ejecuta de manera secuencial a través de la plataforma corporativa, estructurándose en cuatro carriles principales de responsabilidad: Proveedor, Sistema de Proveedores, Aprobador y Contabilizador. El ciclo de vida inicia cuando el proveedor carga los archivos PDF y XML de su comprobante en el portal, el formulario los procesa y registra los datos generales. Tras un registro exitoso del proveedor, automáticamente el sistema almacena el item y le asigna el estado "Enviado". A continuación, el flujo pasa por el Aprobador (Administrador), quien debe realizar una revisión visual, línea por línea, de los datos generales y los documentos de sustento. 
Si el Aprobador detecta inconsistencias operativas, rechaza el documento mediante un pop-up, lo que gatilla al sistema para actualizar el estado a "Rechazado" y finalizar el proceso. Si el documento es conforme, el sistema actualiza el estado a "Recibido" y realiza una consulta externa para validar el Comprobante de Pago Electrónico (CPE) ante la SUNAT. Posteriormente, el flujo avanza hacia el Contabilizador, quien revisa la respuesta de validez tributaria y el estado del contribuyente. Si la validación tributaria no es conforme, se rechaza el documento; de lo contrario, el Contabilizador procede a asentar el comprobante, indicando al sistema que actualice el estado final a "Contabilizado", concluyendo así el flujo. 

Herramientas utilizadas actualmente
Tabla 1. Descripcion de Herramientas
Herramienta	Descripción de uso actual
Módulo de consulta de registros	Interfaz del sistema FormuFacil con filtros rígidos predefinidos (formulario, estado, código, usuario, fechas) para listar comprobantes y exportar reportes.
Interfaz de validación detallada	Pantalla que muestra el flujo de aprobación y desglosa los datos del comprobante (importes, detracciones, fechas) para la revisión humana.
Pop-up de confirmación de aprobación	Cuadro de diálogo interactivo que permite a los aprobadores ingresar comentarios, adjuntar archivos y emitir el veredicto de Aprobar o Rechazar.
Consulta de Validez CPE SUNAT	Servicio integrado en el formulario que devuelve el estado del comprobante (ej. "ACEPTADO") y la condición del contribuyente (ej. "ACTIVO") ante la entidad recaudadora.

Identificación de problemas o deficiencias
A partir del levantamiento del proceso AS-IS y la evaluación de las herramientas tecnológicas actuales, se procedió a analizar la interacción empírica de los usuarios con la plataforma de proveedores. Tomando como base los testimonios documentados de los actores clave involucrados en el flujo de trabajo (consultores, aprobadores y contabilizadores), se ha evidenciado que el modelo actual presenta cuellos de botella significativos que limitan la eficiencia del proceso de cuentas por pagar.

Tabla 2. Deficiencias detectadas
Actor Afectado	Problema o Deficiencia Identificada	Justificación del impacto operativo
Consultor	Limitación técnica en búsquedas relacionales y analíticas	Los filtros del sistema son insuficientes para resolver consultas complejas, como contar comprobantes vencidos, obligando al usuario a realizar búsquedas manuales registro por registro, lo que consume un tiempo extenso.
Aprobador	Desgaste por inspección manual intensiva	La primera validación del documento exige una revisión tediosa, línea por línea, lo que ralentiza el flujo de aprobación y resulta en una alta tasa de rechazos manuales.
Contabilizador	Saturación operativa y riesgo de error en etapa crítica	El personal contable experimenta una alta carga de trabajo al recibir documentos que, a pesar de pasar el primer filtro, presentan errores tributarios o invalidez ante SUNAT, forzando reprocesos tardíos.



Causas de los problemas y Efectos que generan
La raíz de las deficiencias identificadas radica en la rigidez estructural de la plataforma actual y la dependencia absoluta de la validación humana para tareas repetitivas. Por un lado, el módulo de consultas carece de un motor de procesamiento de lenguaje natural, o análisis de datos dinámico, restringiendo a los consultores a usar parámetros de búsqueda estáticos (fechas o códigos exactos) que no responden a las necesidades analíticas del negocio. Por otro lado, en el núcleo transaccional, el sistema actúa como un repositorio documental en sus etapas iniciales; no extrae ni cruza inteligentemente los datos de los archivos PDF/XML contra las reglas de negocio antes de presentarlos a los usuarios. 
Esta carencia de pre-validación tecnológica genera efectos perjudiciales en la cadena de valor contable. La falta de automatización provoca que el Aprobador deba actuar como un lector de datos (revisando línea por línea), lo que incrementa drásticamente los tiempos de ciclo. Consecuentemente, el embudo de revisión se traslada al Contabilizador, quien recibe una alta saturación de comprobantes que debieron ser filtrados o invalidados tempranamente por errores en la SUNAT. Este sobreesfuerzo colectivo retrasa el flujo de los expedientes, aumenta el margen de error humano en una labor crítica y genera un estancamiento en la atención de las obligaciones financieras hacia los proveedores. 

Oportunidades de mejora: Propuesta del Modelo TO BE
Para solucionar estas deficiencias identificadas, se propone una reestructuración del macroproceso (Modelo TO BE) detallado en el Anexo 10, que integra un Asistente Virtual con Inteligencia Artificial Generativa y arquitectura RAG. En este nuevo modelo, el asistente virtual absorbe la carga operativa pesada asumiendo el rol de del primer aprobador. Una vez que el proveedor carga el comprobante, el motor de IA extrae automáticamente los datos registrados en el formulario, valida los adjuntos PDF/XML y los cruza contra las reglas de negocio internas y consulta la API de la SUNAT en tiempo real.
Si el documento incumple alguna directiva o es inválido tributariamente, la IA lo rechaza de forma automática y notifica al proveedor, evitando que el documento erróneo ingrese a la bandeja del personal humano. Si el documento es conforme, la IA lo clasifica como "Pre-Aprobado" y genera un resumen ejecutivo. De esta manera, el rol del personal humano (el Contabilizador) pasa hacia un rol de supervisión estratégica (Human-in-the-loop), limitándose a validar el análisis de la IA y asentar contablemente el documento. Transversalmente a este flujo, la implementación de un agente virtual le da al sistema una capacidad analítica asíncrona, permitiendo que actores como el Consultor utilicen comandos en lenguaje natural para que el asistente filtre bases de datos, cruces variables complejas, como echas de vencimiento y estados, y devuelva estadísticas inmediatas, eliminando la dependencia de búsquedas manuales registro por registro. 

FASE 2. Análisis y especificación de requisitos
A partir del diagnóstico de la Fase 1, se determina que la solución propuesta debe centralizar en dos capacidades fundamentales: la automatización transaccional de la validación de facturas y la asistencia analítica mediante el procesamiento de consultas complejas en lenguaje natural, aliviando así la sobrecarga del personal humano.

Actores del sistema
ACT-01
•	Nombre: Consultor
•	Responsabilidad: Realizar auditorías, monitorear los estados financieros y evaluar el histórico de comprobantes ingresados. 
•	Interacción principal con el sistema: Interactúa mediante lenguaje natural con el asistente virtual para obtener reportes, conteos y gráficos dinámicos sin depender de filtros rígidos. 
ACT-02
•	Nombre: Aprobador (Administrador)
•	Responsabilidad: Supervisa el flujo inicial de los comprobantes y gestiona las excepciones del proceso. 
•	Interacción principal con el sistema: Recibe un resumen de “pre-aprobación” o rechazo generado por la IA en lugar de revisar cada documento línea por línea, actuando como supervisor en casos de ambigüedad. 
ACT-03
•	Nombre: Contabilizador
•	Responsabilidad: Ejecutar la verificación tributaria final y asentar contablemente el documento validado. 
•	Interacción principal con el sistema: Revisa la conformidad final del análisis automatizado de la IA (incluyendo la validación previa de SUNAT) para emitir el veredicto de "Contabilizado" con menor margen de error. 
ACT-04
•	Nombre: Proveedor (Usuario Común)
•	Responsabilidad: Emitir y cargar correctamente los comprobantes de pago (PDF/XML) en la plataforma corporativa. 
•	Interacción principal con el sistema: Carga sus documentos y recibe retroalimentación inmediata por parte del agente virtual en caso de rechazos por errores de validación. 
ACT-05
•	Nombre: Servicio Externo SUNAT
•	Responsabilidad: Proveer de manera oficial el estado del comprobante y la situación del contribuyente emisor. 
•	Interacción principal con el sistema: Se comunica de forma transparente y automatizada con el agente virtual mediante invocación de herramientas (tool-calling) para la verificación de validez CPE. 



Requisitos funcionales
Código	Requisito	Descripción
RF-01	Procesamiento de Lenguaje Natural	El sistema debe comprender intenciones y consultas complejas en texto libre para realizar conteos, agrupaciones y mostrar estados de comprobantes (ej. contabilizados vs. en proceso).
RF-02	Extracción automatizada de datos	El sistema debe extraer automáticamente la información clave desde el formulario, incluyendo los archivos adjuntos (PDF y XML) subidos al portal por el proveedor.
RF-03	Invocación de validación externa (Tool-calling)	El sistema debe ejecutar consultas automatizadas a la API de validación CPE SUNAT para determinar el estado tributario del comprobante y del emisor.
RF-04	Pre-aprobación y rechazo automatizado	El sistema debe evaluar los datos extraídos contra las reglas de negocio; si encuentra inconsistencias operativas o tributarias, debe emitir un rechazo automático; de lo contrario, generar un estado de "Pre-Aprobado".

Requisitos no funcionales
Código	Requisito	Condición de cumplimiento
RNF-01	Precisión e Integridad	El motor conversacional debe mitigar alucinaciones utilizando estrictamente una arquitectura RAG anclada a la base de datos de la empresa, asegurando que las respuestas tengan sustento verificable.
RNF-02	Usabilidad	La interfaz conversacional debe ser intuitiva, permitiendo que usuarios no técnicos formulen preguntas sin conocer la estructura de la base de datos subyacente.
RNF-03	Rendimiento (Latencia)	El tiempo de respuesta de las consultas transaccionales y de validación externa no debe interrumpir la fluidez operativa del usuario en el portal.
RNF-04	Mantenibilidad	El desarrollo de la solución debe ser a medida (pro-code) para garantizar el control total de la arquitectura, la orquestación agéntica y la adaptación a futuros flujos corporativos
RNF-05	Interoperabilidad	El asistente debe integrarse sin fricción técnica con el actual sistema FormuFacil y los servicios web de la SUNAT.

Historias de usuario
Para garantizar que los requisitos funcionales definidos respondan directamente a las necesidades operativas del negocio, se han formulado las siguientes historias de usuario. Estas narrativas capturan la interacción esperada desde la perspectiva de cada actor clave, traduciendo los dolores y cuellos de botella diagnosticados en soluciones de valor tangibles que el asistente virtual deberá proveer para optimizar el proceso de cuentas por pagar

•	HU-01: “Como Consultor, quiero hacer preguntas en texto libre al sistema (ej. cuántos comprobantes han vencido hasta hoy), para obtener recuentos rápidos y gráficos sin tener que filtrar y buscar registro por registro”. 
•	HU-02: “Como Aprobador, quiero que el asistente extraiga y analice automáticamente los datos del comprobante, para no tener que revisar el documento línea por línea y así reducir mi carga de trabajo”. 
•	HU-03: “Como Contabilizadora, quiero que el agente virtual consulte la validez del comprobante en la SUNAT de forma automática antes de que llegue a mi bandeja, para evitar reprocesos y rechazar facturas inválidas tributariamente”. 
•	HU-04:” Como Proveedor, quiero recibir una notificación inmediata si la IA detecta una inconsistencia en mi factura, para poder rectificar y subir un nuevo documento sin esperar la revisión manual”. 

