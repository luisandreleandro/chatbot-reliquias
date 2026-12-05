import { HttpClient, HttpErrorResponse, HttpHeaders } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { firstValueFrom } from 'rxjs';

import {
  CODIGOS,
  ErrorDeApi,
  EventoSSE,
  FormularioHabilitado,
  LlamadaDeTool,
  Mensaje,
  PeticionDeChat,
  Usuario,
} from './chat.models';

/** Dónde se guarda el token en el navegador (demo; en producción lo pone el login del portal). */
const CLAVE_DEL_TOKEN = 'ff_token';

/**
 * Cliente del asistente.
 *
 * Todo el estado vive en **signals**, así que la vista se refresca sola (la app es *zoneless*).
 *
 * Dos cosas que conviene tener claras antes de leer el código:
 *
 * 1. **El token es del usuario**, no del asistente: aquí solo se adjunta el JWT que ya emite el
 *    portal. Las claves de Azure OpenAI y de SQL Server no salen del servidor (si estuvieran aquí,
 *    cualquiera las leería en el navegador).
 * 2. **La respuesta llega en dos tiempos**: las herramientas se anuncian en directo (`tool_start` /
 *    `tool_end`) y el texto llega troceado al terminar el turno. Por eso la interfaz muestra
 *    «consultando…» con la herramienta en curso en lugar de esperar palabras que aún no existen.
 */
@Injectable({ providedIn: 'root' })
export class ChatService {
  private readonly http = inject(HttpClient);

  /** Igual que el backend: `/v1/...`. En desarrollo lo redirige `proxy.conf.json` (sin CORS). */
  private readonly base = '/v1';

  /** Quién es el usuario y qué formularios puede consultar (`GET /v1/me`). */
  readonly usuario = signal<Usuario | null>(null);

  /** Formulario activo: el alcance del agente se define por formulario (RF-19). */
  readonly formulario = signal<FormularioHabilitado | null>(null);

  /** Conversación en curso; se renueva con «nueva conversación». */
  readonly conversacionId = signal<string | null>(null);

  /** Mensajes pintados (incluye el que el asistente está construyendo). */
  readonly mensajes = signal<Mensaje[]>([]);

  /** Hay un turno en marcha: el botón de enviar se bloquea. */
  readonly ocupado = signal(false);

  /** Error que se muestra al usuario (ya traducido; nunca una traza). */
  readonly error = signal<string | null>(null);

  /** Se está validando el token y cargando `/v1/me`. */
  readonly cargando = signal(false);

  /** ¿El usuario ya está identificado? */
  readonly identificado = computed(() => this.usuario() !== null);

  /** `isAdmin` del JWT: es lo que muestra u oculta la pantalla de contexto (T10.5/D82). */
  readonly esAdmin = computed(() => this.usuario()?.es_admin === true);

  private readonly tokenInterno = signal<string>(localStorage.getItem(CLAVE_DEL_TOKEN) ?? '');
  private siguienteId = 1;

  /** ¿Hay token guardado? */
  readonly hayToken = computed(() => this.tokenInterno().trim().length > 0);

  /** Guarda el token (demo) y limpia el estado de la conversación. */
  fijarToken(token: string): void {
    const limpio = token.trim();
    this.tokenInterno.set(limpio);
    if (limpio) {
      localStorage.setItem(CLAVE_DEL_TOKEN, limpio);
    } else {
      localStorage.removeItem(CLAVE_DEL_TOKEN);
    }
  }

  /** Olvida el token y el usuario cargado. */
  cerrarSesion(): void {
    this.fijarToken('');
    this.usuario.set(null);
    this.reiniciar();
  }

  /**
   * Carga la identidad y los formularios habilitados.
   *
   * Es también la forma de comprobar el token: si responde 401, el token no vale; si responde 403,
   * el usuario no tiene `cUsaChatbot='1'`.
   */
  async cargarUsuario(): Promise<void> {
    if (!this.hayToken()) {
      return;
    }
    this.cargando.set(true);
    this.error.set(null);
    try {
      const usuario = await firstValueFrom(
        this.http.get<Usuario>(`${this.base}/me`, { headers: this.cabeceras() }),
      );
      this.usuario.set(usuario);
      // Si el formulario activo ya no está permitido, se pasa al primero disponible.
      const actual = this.formulario();
      if (!actual || !usuario.formularios.some((f) => f.cod_form === actual.cod_form)) {
        this.formulario.set(usuario.formularios[0] ?? null);
      }
    } catch (fallo) {
      this.usuario.set(null);
      this.error.set(this.traducir(fallo));
    } finally {
      this.cargando.set(false);
    }
  }

  /** Empieza una conversación nueva (el servidor abrirá otra sesión). */
  reiniciar(): void {
    this.conversacionId.set(null);
    this.mensajes.set([]);
    this.error.set(null);
    this.siguienteId = 1;
  }

  /**
   * Envía una pregunta y va pintando lo que ocurre.
   *
   * Usa `fetch` en lugar de `HttpClient` porque hay que **leer el cuerpo por partes** (`SSE`);
   * `HttpClient` entrega la respuesta completa al final.
   */
  async enviar(texto: string): Promise<void> {
    const pregunta = texto.trim();
    const codForm = this.formulario()?.cod_form;
    if (!pregunta || codForm === undefined || this.ocupado()) {
      return;
    }

    this.error.set(null);
    this.ocupado.set(true);
    this.agregar({ rol: 'user', texto: pregunta, herramientas: [], artefactos: [], graficos: [] });
    const respuestaId = this.agregar({
      rol: 'assistant',
      texto: '',
      herramientas: [],
      artefactos: [],
      graficos: [],
    });

    const peticion: PeticionDeChat = {
      cod_form: codForm,
      message: pregunta,
      conversation_id: this.conversacionId(),
      stream: true,
    };

    try {
      const respuesta = await fetch(`${this.base}/chat`, {
        method: 'POST',
        headers: this.cabecerasDeFetch(),
        body: JSON.stringify(peticion),
      });

      if (!respuesta.ok) {
        throw await this.errorDeRespuesta(respuesta);
      }
      if (!respuesta.body) {
        throw new Error('La respuesta no trae cuerpo.');
      }

      await this.consumirEventos(respuesta.body, respuestaId);
    } catch (fallo) {
      const mensaje = this.traducir(fallo);
      this.error.set(mensaje);
      this.actualizar(respuestaId, (m) => ({ ...m, error: mensaje, enCurso: undefined }));
    } finally {
      this.ocupado.set(false);
    }
  }

  // ------------------------------------------------------------------ interno

  /**
   * Envía la valoración de una respuesta (`POST /v1/feedback`).
   *
   * El servidor exige el `message_id` del mensaje guardado y comprueba que sea del usuario y de la
   * conversación. Sin ese identificador —que `/v1/chat` empezó a devolver en T8.2 y antes no
   * devolvía— no había forma de decir **a qué** respuesta se refería la valoración.
   */
  async valorar(mensajeLocalId: number, rating: 1 | -1): Promise<void> {
    const mensaje = this.mensajes().find((m) => m.id === mensajeLocalId);
    const conversacion = this.conversacionId();
    if (!mensaje?.messageId || !conversacion) {
      return;
    }

    // Optimista: se pinta la elección y se revierte si el servidor la rechaza.
    this.actualizar(mensajeLocalId, (m) => ({ ...m, valoracion: rating }));
    try {
      await firstValueFrom(
        this.http.post(
          `${this.base}/feedback`,
          {
            conversation_id: conversacion,
            message_id: mensaje.messageId,
            rating,
          },
          { headers: this.cabeceras() },
        ),
      );
    } catch {
      this.actualizar(mensajeLocalId, (m) => ({ ...m, valoracion: undefined }));
      this.error.set('No pude guardar tu valoración. Inténtalo de nuevo.');
    }
  }

  /**
   * Descarga un artefacto **con el token del usuario**.
   *
   * No vale un `<img src="/v1/artifacts/…">`: el endpoint exige la cabecera `Authorization` y el
   * navegador no la envía en una carga de imagen. Así que se pide con `fetch` y se devuelve el
   * contenido; la vista lo convierte en un `blob:` (para pintarlo) o en una descarga.
   */
  async descargarArtefacto(url: string): Promise<Blob> {
    const respuesta = await fetch(url, {
      headers: { Authorization: `Bearer ${this.tokenInterno()}` },
    });
    if (!respuesta.ok) {
      throw await this.errorDeRespuesta(respuesta);
    }
    return await respuesta.blob();
  }

  /**
   * Cabeceras para `HttpClient`.
   *
   * Las comparte la administración del contexto (T10.5): la misma cabecera `Authorization` y el
   * mismo token del usuario — el navegador nunca lleva credenciales de Azure ni de base de datos.
   */
  cabeceras(): HttpHeaders {
    return new HttpHeaders({
      'Content-Type': 'application/json',
      Authorization: `Bearer ${this.tokenInterno()}`,
    });
  }

  /**
   * Cabeceras para `fetch`.
   *
   * `fetch` no acepta `HttpHeaders` (es una clase de Angular), así que aquí va un objeto plano. Se
   * escribe el mismo `Content-Type` a propósito: sin él, el navegador envía el cuerpo como texto y
   * el backend responde 422.
   */
  private cabecerasDeFetch(): Record<string, string> {
    return {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${this.tokenInterno()}`,
    };
  }

  /** Lee el `stream` de eventos y los aplica al mensaje del asistente. */
  private async consumirEventos(cuerpo: ReadableStream<Uint8Array>, mensajeId: number): Promise<void> {
    const lector = cuerpo.getReader();
    const decodificador = new TextDecoder();
    let pendiente = '';

    for (;;) {
      const { done, value } = await lector.read();
      if (done) {
        break;
      }
      pendiente += decodificador.decode(value, { stream: true });

      // Un evento SSE termina en línea en blanco; puede llegar partido entre dos lecturas.
      let corte = pendiente.indexOf('\n\n');
      while (corte !== -1) {
        const bloque = pendiente.slice(0, corte);
        pendiente = pendiente.slice(corte + 2);
        this.aplicarEvento(bloque, mensajeId);
        corte = pendiente.indexOf('\n\n');
      }
    }
  }

  private aplicarEvento(bloque: string, mensajeId: number): void {
    const linea = bloque
      .split('\n')
      .map((l) => l.trim())
      .find((l) => l.startsWith('data:'));
    if (!linea) {
      return;
    }

    let evento: EventoSSE;
    try {
      evento = JSON.parse(linea.slice('data:'.length).trim()) as EventoSSE;
    } catch {
      return; // un evento ilegible no puede tumbar la conversación
    }

    switch (evento.type) {
      case 'tool_start':
        this.actualizar(mensajeId, (m) => ({ ...m, enCurso: evento.name }));
        break;

      case 'tool_end':
        this.actualizar(mensajeId, (m) => ({
          ...m,
          enCurso: undefined,
          herramientas: [
            ...m.herramientas,
            { name: evento.name, ok: evento.ok, ms: evento.ms, error: evento.error ?? null },
          ],
        }));
        break;

      case 'token':
        // Los trozos van llegando en orden: se concatenan tal cual.
        this.actualizar(mensajeId, (m) => ({ ...m, texto: m.texto + evento.text }));
        break;

      case 'done':
        if (!evento.ok) {
          const mensaje = this.traducirMensajeDeError(evento.error);
          this.error.set(mensaje);
          this.actualizar(mensajeId, (m) => ({ ...m, error: mensaje, enCurso: undefined }));
          break;
        }
        if (evento.conversation_id) {
          this.conversacionId.set(evento.conversation_id);
        }
        this.actualizar(mensajeId, (m) => ({
          ...m,
          // `answer` es la respuesta completa: manda sobre lo que se fue concatenando.
          texto: evento.answer ?? m.texto,
          messageId: evento.message_id ?? m.messageId,
          herramientas: evento.tool_calls ?? m.herramientas,
          // La lista final manda: si un evento `artifact` se perdiera, aquí sigue estando.
          artefactos: evento.artifacts ?? m.artefactos,
          graficos: evento.charts ?? m.graficos,
          enCurso: undefined,
        }));
        break;

      case 'chart':
        // El servidor manda los datos del gráfico y **el cliente dibuja** (T9.18).
        this.actualizar(mensajeId, (m) => ({
          ...m,
          graficos: [...m.graficos, { tipo: evento.tipo, titulo: evento.titulo, series: evento.series }],
        }));
        break;

      case 'artifact':
        // Fase 9: el gráfico o el archivo ya está guardado; se pinta bajo la respuesta.
        this.actualizar(mensajeId, (m) => ({
          ...m,
          artefactos: [
            ...m.artefactos,
            {
              id: evento.id,
              kind: evento.kind,
              mime: evento.mime,
              url: evento.url,
              title: evento.title,
            },
          ],
        }));
        break;
    }
  }

  private agregar(parcial: Omit<Mensaje, 'id'>): number {
    const id = this.siguienteId++;
    this.mensajes.update((lista) => [...lista, { ...parcial, id }]);
    return id;
  }

  private actualizar(mensajeId: number, cambio: (mensaje: Mensaje) => Mensaje): void {
    this.mensajes.update((lista) => lista.map((m) => (m.id === mensajeId ? cambio(m) : m)));
  }

  /** Convierte una respuesta HTTP de error en un error con código estable. */
  private async errorDeRespuesta(respuesta: Response): Promise<ErrorDeApiCodificado> {
    let codigo = 'ERROR_HTTP';
    let mensaje = `Error ${respuesta.status}.`;
    try {
      const cuerpo = (await respuesta.json()) as ErrorDeApi;
      codigo = cuerpo.error?.code ?? codigo;
      mensaje = cuerpo.error?.message ?? mensaje;
    } catch {
      // Sin cuerpo JSON: se queda el mensaje por estado.
    }
    if (respuesta.status === 429) {
      const espera = respuesta.headers.get('Retry-After');
      if (espera) {
        mensaje = `Demasiadas preguntas seguidas. Prueba en ${espera} s.`;
      }
    }
    return new ErrorDeApiCodificado(codigo, mensaje, respuesta.status);
  }

  /** Traduce cualquier fallo a una frase que se pueda enseñar. */
  private traducir(fallo: unknown): string {
    if (fallo instanceof ErrorDeApiCodificado) {
      return this.traducirMensajeDeError(fallo.message, fallo.codigo);
    }
    if (fallo instanceof HttpErrorResponse) {
      const cuerpo = fallo.error as ErrorDeApi | null;
      return this.traducirMensajeDeError(cuerpo?.error?.message ?? null, cuerpo?.error?.code);
    }
    return 'No pude conectar con el asistente. Comprueba tu conexión e inténtalo de nuevo.';
  }

  /** Da contexto a los códigos que el usuario puede encontrar. */
  private traducirMensajeDeError(mensaje?: string | null, codigo?: string): string {
    switch (codigo) {
      case CODIGOS.NO_AUTENTICADO:
        return 'Tu sesión no es válida o ha caducado. Vuelve a iniciar sesión.';
      case CODIGOS.SIN_ACCESO:
        return 'Tu usuario no tiene el asistente habilitado.';
      case CODIGOS.FORMULARIO_NO_HABILITADO:
        return 'No tienes acceso a ese formulario.';
      case CODIGOS.LIMITE_EXCEDIDO:
        return mensaje ?? 'Demasiadas preguntas seguidas; inténtalo en un minuto.';
      case CODIGOS.DEPENDENCIA_NO_DISPONIBLE:
        return 'El asistente no puede consultar los datos ahora mismo. Inténtalo de nuevo.';
      default:
        return mensaje || 'No se pudo completar la petición.';
    }
  }
}

/** Error con el código estable de la API, para poder decidir sin leer el mensaje. */
export class ErrorDeApiCodificado extends Error {
  constructor(
    readonly codigo: string,
    mensaje: string,
    readonly estado: number,
  ) {
    super(mensaje);
  }
}

/** Herramientas en curso pintadas como texto corto (lo usa la plantilla). */
export function resumenDeHerramientas(llamadas: LlamadaDeTool[]): string {
  if (llamadas.length === 0) {
    return '';
  }
  const nombres = llamadas.map((l) => l.name).join(', ');
  return llamadas.length === 1 ? nombres : `${llamadas.length} consultas: ${nombres}`;
}
