import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { Artefacto } from './chat.models';
import { ChatService } from './chat.service';

/**
 * Artefactos en el cliente (T9.1): recibirlos por SSE y traerlos **con el token**.
 *
 * Lo que se comprueba es la decisión que no se puede dejar al azar: `/v1/artifacts/{id}` exige la
 * cabecera `Authorization`, así que la imagen no se puede cargar con un `<img src>`; se pide con
 * `fetch` y lo que viaja en la petición es el token del usuario.
 */
describe('ChatService con artefactos', () => {
  let servicio: ChatService;
  let http: HttpTestingController;
  let fetchOriginal: typeof fetch;

  /** Respuesta SSE con los eventos indicados, como la manda el backend. */
  function respuestaSSE(eventos: object[]): Response {
    const texto = eventos.map((evento) => `data: ${JSON.stringify(evento)}\n\n`).join('');
    const bytes = new TextEncoder().encode(texto);
    const cuerpo = new ReadableStream<Uint8Array>({
      start(controlador) {
        controlador.enqueue(bytes);
        controlador.close();
      },
    });
    return new Response(cuerpo, { status: 200 });
  }

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        // La aplicación es *zoneless*: sin esto, TestBed exige Zone.js y falla con NG0908.
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
      ],
    });
    servicio = TestBed.inject(ChatService);
    http = TestBed.inject(HttpTestingController);
    servicio.fijarToken('token-de-prueba');
    servicio.formulario.set({ cod_form: 1092, nombre: 'Registro de Comprobantes', prefijo: 'COM1' });
    fetchOriginal = globalThis.fetch;
  });

  afterEach(() => {
    http.verify();
    globalThis.fetch = fetchOriginal;
    localStorage.removeItem('ff_token');
  });

  it('el evento `artifact` deja el gráfico en el mensaje', async () => {
    globalThis.fetch = (() =>
      Promise.resolve(
        respuestaSSE([
          { type: 'artifact', id: 'a1', kind: 'chart', mime: 'image/png', url: '/v1/artifacts/a1', title: 'NO CUMPLE por sección' },
          { type: 'done', ok: true, conversation_id: 'c1', message_id: 'm1', answer: 'Listo.' },
        ]),
      )) as typeof fetch;

    await servicio.enviar('hazme un gráfico');

    const respuesta = servicio.mensajes().at(-1);
    expect(respuesta?.artefactos.length).toBe(1);
    expect(respuesta?.artefactos[0]).toEqual({
      id: 'a1',
      kind: 'chart',
      mime: 'image/png',
      url: '/v1/artifacts/a1',
      title: 'NO CUMPLE por sección',
    } satisfies Artefacto);
  });

  it('la lista final del evento `done` manda sobre los eventos parciales', async () => {
    globalThis.fetch = (() =>
      Promise.resolve(
        respuestaSSE([
          { type: 'artifact', id: 'a1', kind: 'chart', mime: 'image/png', url: '/v1/artifacts/a1', title: 'Uno' },
          {
            type: 'done',
            ok: true,
            conversation_id: 'c1',
            message_id: 'm1',
            answer: 'Listo.',
            artifacts: [
              { id: 'a1', kind: 'chart', mime: 'image/png', url: '/v1/artifacts/a1', title: 'Uno' },
              { id: 'a2', kind: 'chart', mime: 'image/png', url: '/v1/artifacts/a2', title: 'Dos' },
            ],
          },
        ]),
      )) as typeof fetch;

    await servicio.enviar('dos gráficos');

    expect(servicio.mensajes().at(-1)?.artefactos.map((a) => a.id)).toEqual(['a1', 'a2']);
  });

  it('descarga un artefacto con el token del usuario', async () => {
    let cabeceras: Record<string, string> | undefined;
    globalThis.fetch = ((url: string, opciones?: RequestInit) => {
      cabeceras = opciones?.headers as Record<string, string>;
      return Promise.resolve(new Response(new Blob([new Uint8Array([1, 2, 3])]), { status: 200 }));
    }) as typeof fetch;

    const contenido = await servicio.descargarArtefacto('/v1/artifacts/a1');

    expect(cabeceras?.['Authorization']).toBe('Bearer token-de-prueba');
    expect(await contenido.arrayBuffer()).toEqual(new Uint8Array([1, 2, 3]).buffer);
  });

  it('un artefacto que el servidor rechaza se convierte en error legible', async () => {
    globalThis.fetch = (() =>
      Promise.resolve(
        new Response(JSON.stringify({ error: { code: 'NO_ENCONTRADO', message: 'no está' } }), {
          status: 404,
          headers: { 'Content-Type': 'application/json' },
        }),
      )) as typeof fetch;

    await expectAsync(servicio.descargarArtefacto('/v1/artifacts/otro')).toBeRejected();
  });
});
