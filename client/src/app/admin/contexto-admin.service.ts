import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { firstValueFrom } from 'rxjs';

import { ChatService } from '../chat/chat.service';
import {
  CambioDeContexto,
  CambioEnHistorial,
  EntradaDeContexto,
  EntradaDeContextoIn,
} from './contexto-admin.models';

/** Forma del error de la API: `{error: {code, message}}` (`app/core/errors.py`). */
interface ErrorDeApi {
  error?: { code?: string; message?: string };
}

/**
 * Cliente de la administración del contexto por formulario (T10.5, RF-26/D82).
 *
 * Todo el estado vive en **signals** (la app es *zoneless*). El token lo pone `ChatService`: aquí
 * **no** hay credenciales de Azure ni de base de datos — el navegador solo lleva el JWT del usuario,
 * y el rol de administrador lo vuelve a comprobar el servidor en cada llamada, así que ocultar esta
 * pantalla es usabilidad, no seguridad.
 *
 * Las escrituras **no** refrescan solas la lista: devuelven `true`/`false` y quien orquesta (el
 * componente) decide qué recargar. Así el servicio no tiene que saber si el historial está abierto.
 */
@Injectable({ providedIn: 'root' })
export class ContextoAdminService {
  private readonly http = inject(HttpClient);
  private readonly chat = inject(ChatService);

  /** Igual que el backend; en desarrollo lo redirige `proxy.conf.json`. */
  private readonly base = '/v1/admin';

  /** Entradas del formulario cargado (incluidas las inactivas). */
  readonly entradas = signal<EntradaDeContexto[]>([]);

  /** Últimos cambios del formulario cargado (se piden solo si se está viendo el historial). */
  readonly historial = signal<CambioEnHistorial[]>([]);

  /** Formulario cargado. */
  readonly codForm = signal<number | null>(null);

  /** Hay una lectura en curso. */
  readonly cargando = signal(false);

  /** Hay un alta/cambio/baja en curso. */
  readonly guardando = signal(false);

  /** Error mostrable (ya traducido; nunca una traza). */
  readonly error = signal<string | null>(null);

  /** Cuántas entradas hay cargadas. */
  readonly total = computed(() => this.entradas().length);

  /** Carga el contexto de un formulario (con las inactivas: hay que poder reactivarlas). */
  async cargar(codForm: number): Promise<void> {
    this.codForm.set(codForm);
    this.cargando.set(true);
    this.error.set(null);
    try {
      const respuesta = await firstValueFrom(
        this.http.get<{ entradas?: EntradaDeContexto[] }>(
          `${this.base}/formularios/${codForm}/contexto`,
          {
            headers: this.chat.cabeceras(),
            params: { incluir_inactivos: 'true' },
          },
        ),
      );
      this.entradas.set(respuesta.entradas ?? []);
    } catch (fallo) {
      this.entradas.set([]);
      this.error.set(this.mensajeDeError(fallo));
    } finally {
      this.cargando.set(false);
    }
  }

  /** Carga el historial de cambios del formulario (RF-26). */
  async cargarHistorial(codForm: number): Promise<void> {
    this.error.set(null);
    try {
      const respuesta = await firstValueFrom(
        this.http.get<{ cambios?: CambioEnHistorial[] }>(
          `${this.base}/formularios/${codForm}/contexto/historial`,
          {
            headers: this.chat.cabeceras(),
            params: { limite: '50' },
          },
        ),
      );
      this.historial.set(respuesta.cambios ?? []);
    } catch (fallo) {
      this.historial.set([]);
      this.error.set(this.mensajeDeError(fallo));
    }
  }

  /** Da de alta una entrada. Devuelve `true` si quedó guardada. */
  async crear(codForm: number, entrada: EntradaDeContextoIn): Promise<boolean> {
    return this.escribir(() =>
      firstValueFrom(
        this.http.post(`${this.base}/formularios/${codForm}/contexto`, entrada, {
          headers: this.chat.cabeceras(),
        }),
      ),
    );
  }

  /** Cambia una entrada. Devuelve `true` si quedó guardada. */
  async actualizar(id: string, cambios: CambioDeContexto): Promise<boolean> {
    return this.escribir(() =>
      firstValueFrom(
        this.http.patch(`${this.base}/contexto/${id}`, cambios, {
          headers: this.chat.cabeceras(),
        }),
      ),
    );
  }

  /** Da de baja una entrada. Devuelve `true` si se borró. */
  async borrar(id: string): Promise<boolean> {
    return this.escribir(() =>
      firstValueFrom(
        this.http.delete(`${this.base}/contexto/${id}`, { headers: this.chat.cabeceras() }),
      ),
    );
  }

  /** Vacía el estado (al cerrar la pantalla). */
  limpiar(): void {
    this.entradas.set([]);
    this.historial.set([]);
    this.codForm.set(null);
    this.error.set(null);
    this.cargando.set(false);
    this.guardando.set(false);
  }

  private async escribir(accion: () => Promise<unknown>): Promise<boolean> {
    this.guardando.set(true);
    this.error.set(null);
    try {
      await accion();
      return true;
    } catch (fallo) {
      this.error.set(this.mensajeDeError(fallo));
      return false;
    } finally {
      this.guardando.set(false);
    }
  }

  /**
   * Traduce el fallo a algo que se pueda enseñar.
   *
   * El **400** del validador trae el motivo exacto («no se admiten instrucciones para el
   * asistente», «no puede pasar de 400 caracteres»): se muestra **tal cual**, que es lo que el
   * administrador necesita para corregirlo.
   */
  private mensajeDeError(fallo: unknown): string {
    if (fallo instanceof HttpErrorResponse) {
      const mensaje = (fallo.error as ErrorDeApi | null)?.error?.message;
      if (fallo.status === 403) {
        return mensaje ?? 'No tienes permisos de administrador.';
      }
      if (fallo.status === 404) {
        return mensaje ?? 'El formulario o la entrada no existen.';
      }
      if (mensaje) {
        return mensaje;
      }
    }
    return 'No se pudo completar la operación. Inténtalo de nuevo.';
  }
}
