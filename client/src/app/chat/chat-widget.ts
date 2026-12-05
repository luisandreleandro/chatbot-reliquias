import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  OnDestroy,
  computed,
  effect,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';

import { ContextoAdmin } from '../admin/contexto-admin';
import { ChatService } from './chat.service';
import { Artefacto, MAX_CARACTERES_MENSAJE } from './chat.models';
import { GraficoComponent } from './grafico';

/**
 * Widget del asistente: un icono flotante abajo a la derecha que abre un panel pegado a la esquina
 * inferior derecha.
 *
 * Medidas del diseño (las pidió el equipo):
 * - El **icono** está a 40 px de la derecha y 40 px de abajo.
 * - El **panel** va pegado (0 px) abajo y a la derecha, ocupa el **60 %** del alto y el **50 %** del
 *   ancho, con un **mínimo de 780 px** y un botón de cerrar arriba.
 * - Es responsivo: en pantallas estrechas el panel pasa a ancho completo (ver `chat-widget.css`).
 */
@Component({
  selector: 'ff-chat-widget',
  imports: [FormsModule, ContextoAdmin, GraficoComponent],
  templateUrl: './chat-widget.html',
  styleUrl: './chat-widget.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ChatWidget implements OnDestroy {
  protected readonly chat = inject(ChatService);

  private readonly listaDeMensajes = viewChild<ElementRef<HTMLDivElement>>('lista');
  private readonly campoDeTexto = viewChild<ElementRef<HTMLTextAreaElement>>('entrada');

  /** ¿Está abierto el panel? */
  protected readonly abierto = signal(false);

  /** ¿Está abierta la administración del contexto? (solo si el usuario es administrador). */
  protected readonly adminAbierto = signal(false);

  /** Texto que el usuario está escribiendo. */
  protected readonly borrador = signal('');

  /** Token que se pega en la demo cuando no hay ninguno guardado. */
  protected readonly tokenPegado = signal('');

  /**
   * URLs `blob:` de los artefactos ya descargados, por identificador.
   *
   * Hacen falta porque `/v1/artifacts/{id}` exige la cabecera `Authorization`: un
   * `<img src="/v1/artifacts/…">` daría 401. Se piden con `fetch` (con el token) y se pinta el
   * resultado. Se revocan al destruir el componente para no filtrar memoria.
   */
  private readonly previas = signal<Record<string, string>>({});
  private readonly pedidas = new Set<string>();

  protected readonly limite = MAX_CARACTERES_MENSAJE;

  /** Se puede enviar si hay formulario, texto y no hay turno en marcha. */
  protected readonly puedeEnviar = computed(
    () =>
      !this.chat.ocupado() &&
      this.chat.formulario() !== null &&
      this.borrador().trim().length > 0,
  );

  /** Cuánto del límite del mensaje se ha usado (la barra de aviso aparece al final). */
  protected readonly cercaDelLimite = computed(() => this.borrador().length > this.limite * 0.9);

  constructor() {
    // Al abrir: cargar identidad (si hace falta) y llevar el foco al campo de texto.
    effect(() => {
      if (!this.abierto()) {
        return;
      }
      if (!this.chat.identificado() && this.chat.hayToken()) {
        void this.chat.cargarUsuario();
      }
      queueMicrotask(() => this.campoDeTexto()?.nativeElement.focus());
    });

    // Al llegar mensajes nuevos (o crecer el último), bajar al final.
    effect(() => {
      this.chat.mensajes();
      queueMicrotask(() => {
        const contenedor = this.listaDeMensajes()?.nativeElement;
        if (contenedor) {
          contenedor.scrollTop = contenedor.scrollHeight;
        }
      });
    });

    // Cada artefacto nuevo se descarga una vez para poder pintarlo. Los **gráficos** no: esos los
    // dibuja el cliente con los datos que ya trae el mensaje (T9.18), así que solo se baja la
    // imagen si el usuario pulsa «Descargar».
    effect(() => {
      for (const mensaje of this.chat.mensajes()) {
        for (const artefacto of mensaje.artefactos) {
          if (artefacto.kind !== 'chart') {
            void this.preparar(artefacto);
          }
        }
      }
    });
  }

  /** ¿El artefacto es la imagen de un gráfico? Esos los dibuja el cliente (T9.18). */
  protected esGrafico(artefacto: Artefacto): boolean {
    return artefacto.kind === 'chart';
  }

  /** URL `blob:` del artefacto, si ya se descargó (lo que se pinta en la vista). */
  protected previaDe(artefacto: Artefacto): string | null {
    return this.previas()[artefacto.id] ?? null;
  }

  /** Descarga el artefacto (una sola vez) y guarda su URL local. */
  private async preparar(artefacto: Artefacto): Promise<void> {
    if (this.pedidas.has(artefacto.id) || !artefacto.url) {
      return;
    }
    this.pedidas.add(artefacto.id);
    try {
      const contenido = await this.chat.descargarArtefacto(artefacto.url);
      this.previas.update((mapa) => ({ ...mapa, [artefacto.id]: URL.createObjectURL(contenido) }));
    } catch {
      // Un artefacto que no se puede traer no debe romper el chat: se queda sin miniatura y el
      // enlace de descarga lo volverá a intentar.
      this.pedidas.delete(artefacto.id);
    }
  }

  /** Descarga con el nombre que puso la tool (el navegador no puede usar `download` con `blob:`). */
  protected descargar(artefacto: Artefacto): void {
    void (async () => {
      try {
        const contenido = await this.chat.descargarArtefacto(artefacto.url);
        const enlace = document.createElement('a');
        enlace.href = URL.createObjectURL(contenido);
        enlace.download = nombreDeArchivo(artefacto);
        enlace.click();
        URL.revokeObjectURL(enlace.href);
      } catch {
        this.chat.error.set('No pude descargar el archivo. Inténtalo de nuevo.');
      }
    })();
  }

  ngOnDestroy(): void {
    for (const url of Object.values(this.previas())) {
      URL.revokeObjectURL(url);
    }
    this.previas.set({});
  }

  protected alternar(): void {
    this.abierto.update((valor) => !valor);
  }

  protected cerrar(): void {
    this.abierto.set(false);
  }

  protected guardarToken(): void {
    this.chat.fijarToken(this.tokenPegado());
    this.tokenPegado.set('');
    void this.chat.cargarUsuario();
  }

  protected cambiarFormulario(codForm: number): void {
    const formulario = this.chat.usuario()?.formularios.find((f) => f.cod_form === codForm);
    if (formulario) {
      this.chat.formulario.set(formulario);
      // Cambiar de formulario abre otra conversación: el estado de trabajo es por formulario.
      this.chat.reiniciar();
    }
  }

  /**
   * Valora una respuesta.
   *
   * El identificador que viaja al servidor es el del mensaje guardado (`messageId`), no el local de
   * la lista: `POST /v1/feedback` comprueba que ese mensaje sea del usuario y de la conversación.
   */
  protected valorar(mensajeId: number, rating: 1 | -1): void {
    void this.chat.valorar(mensajeId, rating);
  }

  protected enviar(): void {
    if (!this.puedeEnviar()) {
      return;
    }
    const texto = this.borrador();
    this.borrador.set('');
    void this.chat.enviar(texto);
  }

  /** Enter envía; Mayús+Enter hace salto de línea. */
  protected alPulsarEnter(evento: KeyboardEvent): void {
    if (evento.key === 'Enter' && !evento.shiftKey) {
      evento.preventDefault();
      this.enviar();
    }
  }
}

/** Nombre del archivo descargado, derivado del título que puso la tool. */
function nombreDeArchivo(artefacto: Artefacto): string {
  const base = (artefacto.title || 'grafico').replace(/[^\p{L}\p{N} ._-]/gu, '').trim() || 'grafico';
  if (artefacto.mime.includes('png')) {
    return `${base}.png`;
  }
  if (artefacto.mime.includes('svg')) {
    return `${base}.svg`;
  }
  if (artefacto.mime.includes('csv')) {
    return `${base}.csv`;
  }
  return base;
}
