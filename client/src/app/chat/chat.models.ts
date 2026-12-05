/**
 * Tipos del contrato del asistente.
 *
 * Están calcados del backend (`app/api/schemas.py` y los eventos SSE de `app/api/chat.py`), que es
 * la fuente de verdad. Si el backend cambia, esto cambia: no hay generación automática todavía, y
 * es a propósito (un `openapi.json` generado se puede añadir en cualquier momento, ver
 * `docs/11_INTEGRACION_FRONT.md`).
 */

/** Un formulario que el usuario puede consultar (`cUsaChatbot='1'` en el servidor). */
export interface FormularioHabilitado {
  cod_form: number;
  nombre: string;
  prefijo: string | null;
}

/** Respuesta de `GET /v1/me`: quién es el usuario y a qué formularios tiene acceso. */
export interface Usuario {
  username: string;
  es_aprobador: boolean;
  /**
   * Claim `isAdmin` del JWT: habilita la pantalla de administración del contexto (T10.5/D82).
   * El backend lo vuelve a comprobar en cada llamada, así que ocultar la pantalla es usabilidad.
   */
  es_admin: boolean;
  formularios: FormularioHabilitado[];
}

/** Cuerpo de `POST /v1/chat`. `cod_form` es obligatorio: todo el alcance del bot va por formulario. */
export interface PeticionDeChat {
  cod_form: number;
  message: string;
  conversation_id?: string | null;
  stream?: boolean;
}

/**
 * Tope del mensaje del usuario, en caracteres.
 *
 * Es el mismo límite que valida el backend (`MAX_CARACTERES_MENSAJE` en `app/api/schemas.py`): si se
 * pasa, responde 422 antes de gastar un solo token del modelo. Se comprueba aquí para no dejar
 * escribir algo que se va a rechazar.
 */
export const MAX_CARACTERES_MENSAJE = 2000;

/** Una herramienta que el agente usó para responder. */
export interface LlamadaDeTool {
  name: string;
  ok: boolean;
  error?: string | null;
  ms: number;
}

/** Archivo generado por una tool (gráficos y exportaciones, Fase 9). */
export interface Artefacto {
  id: string;
  kind: string;
  mime: string;
  url: string;
  title: string;
}

/** Una serie de un gráfico: su nombre, sus cifras y la etiqueta de cada punto. */
export interface SerieDeGrafico {
  titulo: string;
  data: number[];
  etiquetas: string[];
}

/**
 * Gráfico que **dibuja el cliente** (T9.18): el servidor manda los datos, no la imagen.
 *
 * Es el contrato que produce `crear_grafico` (y el gráfico automático de un reparto):
 * `tipo` ∈ `bar`/`pie`/`line`, el título, y una o varias series.
 */
export interface Grafico {
  tipo: string;
  titulo: string;
  series: SerieDeGrafico[];
}

/** Consumo del turno, para poder mostrar el coste. */
export interface UsoDeTokens {
  prompt_tokens: number;
  completion_tokens: number;
}

/** Respuesta de `POST /v1/chat` (sin `stream`). */
export interface RespuestaDeChat {
  conversation_id: string;
  /** Identificador del mensaje guardado: es lo que se envía al valorar la respuesta. */
  message_id: string;
  answer: string;
  tool_calls: LlamadaDeTool[];
  artifacts: Artefacto[];
  charts: Grafico[];
  usage: UsoDeTokens;
  request_id: string;
}

/** Cuerpo de `POST /v1/feedback`. */
export interface PeticionDeFeedback {
  conversation_id: string;
  message_id: string;
  /** 1 = útil, -1 = no me sirvió, 0 = neutral. */
  rating: number;
  comment?: string | null;
}

/**
 * Eventos del modo `stream: true` (SSE).
 *
 * Ojo con lo que promete cada uno: `tool_start`/`tool_end` salen **en directo** mientras el agente
 * trabaja, y `token` trae la respuesta **troceada al final del turno** (el deployment actual no
 * permite *streaming* del modelo con *function calling*, así que el texto ya está completo). El
 * cliente debe mostrar progreso con las tools, no esperar a que lleguen palabras poco a poco.
 */
export type EventoSSE =
  | { type: 'tool_start'; name: string }
  | { type: 'tool_end'; name: string; ok: boolean; ms: number; error?: string | null }
  | { type: 'artifact'; id: string; kind: string; mime: string; url: string; title: string }
  | { type: 'chart'; tipo: string; titulo: string; series: SerieDeGrafico[] }
  | { type: 'token'; text: string }
  | {
      type: 'done';
      ok: boolean;
      /** Solo si `ok === false`. */
      error?: string;
      request_id?: string;
      /** Solo si `ok === true`. */
      conversation_id?: string;
      message_id?: string;
      answer?: string;
      usage?: UsoDeTokens;
      tool_calls?: LlamadaDeTool[];
      artifacts?: Artefacto[];
      charts?: Grafico[];
    };

/** Cuerpo de error de la API: `{error: {code, message}}`. El `code` es estable. */
export interface ErrorDeApi {
  error: {
    code: string;
    message: string;
  };
}

/** Códigos de error que el cliente distingue (ver `app/core/errors.py`). */
export const CODIGOS = {
  NO_AUTENTICADO: 'NO_AUTENTICADO',
  SIN_ACCESO: 'SIN_ACCESO',
  FORMULARIO_NO_HABILITADO: 'FORMULARIO_NO_HABILITADO',
  NO_ENCONTRADO: 'NO_ENCONTRADO',
  LIMITE_EXCEDIDO: 'LIMITE_EXCEDIDO',
  CUERPO_DEMASIADO_GRANDE: 'CUERPO_DEMASIADO_GRANDE',
  CUERPO_SIN_LONGITUD: 'CUERPO_SIN_LONGITUD',
  DEPENDENCIA_NO_DISPONIBLE: 'DEPENDENCIA_NO_DISPONIBLE',
  PETICION_RECHAZADA: 'PETICION_RECHAZADA',
} as const;

/** Un mensaje pintado en la conversación (estado de la vista, no del contrato). */
export interface Mensaje {
  id: number;
  rol: 'user' | 'assistant';
  texto: string;
  herramientas: LlamadaDeTool[];
  /** Gráficos y archivos que produjo el turno (Fase 9): se pintan bajo la respuesta. */
  artefactos: Artefacto[];
  /** Gráficos para dibujar en el cliente (T9.18): llegan por SSE y en la lista final. */
  graficos: Grafico[];
  error?: string;
  /** Herramienta que se está ejecutando ahora mismo, si el turno sigue en marcha. */
  enCurso?: string;
  /** Identificador del mensaje en el servidor: sin él, la respuesta no se puede valorar. */
  messageId?: string;
  /** Valoración ya enviada (1 o -1), para no preguntar dos veces. */
  valoracion?: number;
}
