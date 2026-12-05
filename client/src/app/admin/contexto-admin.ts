import { ChangeDetectionStrategy, Component, OnInit, computed, inject, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { ChatService } from '../chat/chat.service';
import { ContextoAdminService } from './contexto-admin.service';
import {
  CambioDeContexto,
  CambioEnHistorial,
  EntradaDeContexto,
  EntradaDeContextoIn,
  LARGO_MAXIMO_CLAVE,
  LARGO_MAXIMO_VALOR,
  PRIORIDAD_MAXIMA,
  PRIORIDAD_MINIMA,
  PRIORIDAD_POR_DEFECTO,
  TIPOS,
  TIPOS_DE_TERMINO,
  TipoDeContexto,
} from './contexto-admin.models';

/**
 * Pantalla de administración del contexto por formulario (T10.5, RF-26/D82).
 *
 * Listado, alta, edición, baja e historial. **Solo aparece** para quien trae `es_admin: true` en
 * `/v1/me` (el widget decide si enseña el botón); el servidor vuelve a comprobar el rol en cada
 * llamada, así que esto es usabilidad y no una barrera de seguridad.
 *
 * El formulario se elige con su **código**: un administrador puede tocar cualquier formulario que
 * exista, no solo los que consulta. Las sugerencias del `datalist` son los suyos, para no tener que
 * recordar el número.
 */
@Component({
  selector: 'ff-contexto-admin',
  imports: [FormsModule],
  templateUrl: './contexto-admin.html',
  styleUrl: './contexto-admin.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ContextoAdmin implements OnInit {
  protected readonly api = inject(ContextoAdminService);
  private readonly chat = inject(ChatService);

  /** Lo escucha el widget, que es quien abre esta pantalla. */
  readonly cerrado = output<void>();

  protected readonly tipos = TIPOS;
  protected readonly formularios = computed(() => this.chat.usuario()?.formularios ?? []);
  protected readonly limiteClave = LARGO_MAXIMO_CLAVE;
  protected readonly limiteValor = LARGO_MAXIMO_VALOR;
  protected readonly minimoPrioridad = PRIORIDAD_MINIMA;
  protected readonly maximoPrioridad = PRIORIDAD_MAXIMA;

  /** Formulario escrito en el selector (puede no ser uno de los suyos). */
  protected readonly codFormTexto = signal<number | null>(null);

  /** ¿Se está viendo el historial en lugar del listado? */
  protected readonly viendoHistorial = signal(false);

  /** Entrada en edición (`null` = se está dando de alta). */
  protected readonly editandoId = signal<string | null>(null);

  /** Borrador del formulario, para el alta y para la edición. */
  protected readonly borrador = signal<EntradaDeContextoIn>(this.enBlanco());

  /** Se puede guardar si hay formulario, clave y valor. */
  protected readonly puedeGuardar = computed(() => {
    const datos = this.borrador();
    return (
      !this.api.guardando() &&
      this.codFormTexto() !== null &&
      datos.clave.trim().length > 0 &&
      datos.valor.trim().length > 0
    );
  });

  ngOnInit(): void {
    const inicial =
      this.chat.formulario()?.cod_form ?? this.formularios()[0]?.cod_form ?? null;
    this.codFormTexto.set(inicial);
    if (inicial !== null) {
      void this.api.cargar(inicial);
    }
  }

  /** El usuario escribió (o eligió) un formulario: se recuerda, no se carga todavía. */
  protected cambiarFormulario(valor: unknown): void {
    const numero = Number(valor);
    this.codFormTexto.set(Number.isFinite(numero) && numero > 0 ? numero : null);
  }

  /** Carga el contexto del formulario escrito y vuelve al listado. */
  protected async cargar(): Promise<void> {
    const codForm = this.codFormTexto();
    if (codForm === null) {
      return;
    }
    this.viendoHistorial.set(false);
    this.cancelarEdicion();
    await this.api.cargar(codForm);
  }

  /** Alterna entre el listado y el historial. */
  protected async alternarHistorial(): Promise<void> {
    const verHistorial = !this.viendoHistorial();
    this.viendoHistorial.set(verHistorial);
    const codForm = this.api.codForm();
    if (verHistorial && codForm !== null) {
      await this.api.cargarHistorial(codForm);
    }
  }

  /** Pasa una entrada al formulario para editarla. */
  protected editar(entrada: EntradaDeContexto): void {
    this.editandoId.set(entrada.id);
    this.viendoHistorial.set(false);
    this.borrador.set({
      tipo: entrada.tipo,
      clave: entrada.clave,
      valor: entrada.valor,
      campo: entrada.campo,
      prioridad: entrada.prioridad,
    });
  }

  /** Deja el formulario en blanco (alta). */
  protected cancelarEdicion(): void {
    this.editandoId.set(null);
    this.borrador.set(this.enBlanco());
  }

  /** Alta o cambio, según haya una entrada en edición. */
  protected async guardar(): Promise<void> {
    const codForm = this.codFormTexto();
    if (codForm === null || !this.puedeGuardar()) {
      return;
    }
    const datos = this.normalizado();
    const id = this.editandoId();
    const guardado =
      id === null ? await this.api.crear(codForm, datos) : await this.api.actualizar(id, this.cambio(datos));
    if (guardado) {
      this.cancelarEdicion();
      await this.refrescar();
    }
  }

  /** Activa o desactiva una entrada sin abrirla en el formulario. */
  protected async alternarActivo(entrada: EntradaDeContexto): Promise<void> {
    const cambiado = await this.api.actualizar(entrada.id, { activo: !entrada.activo });
    if (cambiado) {
      await this.refrescar();
    }
  }

  /** Da de baja una entrada (con confirmación: no se puede deshacer desde aquí). */
  protected async borrar(entrada: EntradaDeContexto): Promise<void> {
    const confirmado = window.confirm(`¿Dar de baja «${entrada.clave}»?`);
    if (!confirmado) {
      return;
    }
    const borrada = await this.api.borrar(entrada.id);
    if (borrada) {
      await this.refrescar();
    }
  }

  /** Cierra la pantalla (el widget la oculta). */
  protected cerrar(): void {
    this.api.limpiar();
    this.cerrado.emit();
  }

  /** Cambia un campo del borrador (la plantilla no puede mutar la señal directamente). */
  protected actualizarBorrador(parcial: Partial<EntradaDeContextoIn>): void {
    this.borrador.update((actual) => ({ ...actual, ...parcial }));
  }

  /** Etiqueta legible del tipo. */
  protected etiquetaDeTipo(tipo: TipoDeContexto): string {
    return TIPOS.find((opcion) => opcion.valor === tipo)?.etiqueta ?? tipo;
  }

  /** ¿Es un tipo que alimenta la búsqueda de campos (y no el prompt)? */
  protected esTermino(tipo: TipoDeContexto): boolean {
    return TIPOS_DE_TERMINO.includes(tipo);
  }

  /** Ayuda del tipo que se está editando. */
  protected ayudaDelTipo(tipo: TipoDeContexto): string {
    return TIPOS.find((opcion) => opcion.valor === tipo)?.ayuda ?? '';
  }

  /** Resumen de un cambio del historial: la clave y el valor que quedaron. */
  protected resumenDeCambio(cambio: CambioEnHistorial): string {
    const datos = (cambio.despues ?? cambio.antes) as Record<string, unknown> | null;
    if (!datos) {
      return '—';
    }
    const clave = String(datos['clave'] ?? '');
    const valor = String(datos['valor'] ?? '');
    return `${clave} = ${valor}`;
  }

  /** Fecha legible del cambio. */
  protected fechaDeCambio(cambio: CambioEnHistorial): string {
    if (!cambio.creado_en) {
      return '';
    }
    const momento = new Date(cambio.creado_en);
    return Number.isNaN(momento.getTime()) ? cambio.creado_en : momento.toLocaleString();
  }

  private async refrescar(): Promise<void> {
    const codForm = this.api.codForm() ?? this.codFormTexto();
    if (codForm === null) {
      return;
    }
    await this.api.cargar(codForm);
    if (this.viendoHistorial()) {
      await this.api.cargarHistorial(codForm);
    }
  }

  private enBlanco(): EntradaDeContextoIn {
    return {
      tipo: 'termino',
      clave: '',
      valor: '',
      campo: null,
      prioridad: PRIORIDAD_POR_DEFECTO,
    };
  }

  private normalizado(): EntradaDeContextoIn {
    const datos = this.borrador();
    const campo = (datos.campo ?? '').trim();
    return {
      ...datos,
      clave: datos.clave.trim(),
      valor: datos.valor.trim(),
      campo: campo.length > 0 ? campo : null,
    };
  }

  /** Cambio parcial para `PATCH`: `campo` solo se envía si tiene valor (no se puede vaciar). */
  private cambio(datos: EntradaDeContextoIn): CambioDeContexto {
    const cambio: CambioDeContexto = {
      clave: datos.clave,
      valor: datos.valor,
      prioridad: datos.prioridad,
    };
    if (datos.campo) {
      cambio.campo = datos.campo;
    }
    return cambio;
  }
}
