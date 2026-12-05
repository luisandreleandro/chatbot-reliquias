/**
 * Tipos del contrato de administración del contexto (`app/api/admin.py`).
 *
 * Calcados del backend, que es la fuente de verdad: si el backend cambia, esto cambia (no hay
 * generación automática, ver `docs/11_INTEGRACION_FRONT.md`).
 */

/** Tipos admitidos por el backend (los valida el repositorio, no solo la API). */
export type TipoDeContexto = 'sinonimo' | 'termino' | 'regla' | 'asuncion';

/** Una entrada de contexto tal como la devuelve la API (activa o no). */
export interface EntradaDeContexto {
  id: string;
  cod_form: number;
  tipo: TipoDeContexto;
  clave: string;
  valor: string;
  campo: string | null;
  prioridad: number;
  activo: boolean;
  creado_por: string;
  creado_en: string | null;
  actualizado_por: string | null;
  actualizado_en: string | null;
}

/** Alta de una entrada (`POST /v1/admin/formularios/{cod_form}/contexto`). */
export interface EntradaDeContextoIn {
  tipo: TipoDeContexto;
  clave: string;
  valor: string;
  campo: string | null;
  prioridad: number;
}

/**
 * Cambio parcial (`PATCH /v1/admin/contexto/{id}`): solo se envía lo que se toca.
 *
 * `campo` no se puede **vaciar** desde aquí (omitirlo significa «no cambiar»): para quitar el ancla
 * de un término hay que dar de baja la entrada y crearla de nuevo. Es una decisión del backend, no
 * un olvido del cliente.
 */
export interface CambioDeContexto {
  clave?: string;
  valor?: string;
  campo?: string;
  prioridad?: number;
  activo?: boolean;
}

/** Un evento del historial de cambios (RF-26). */
export interface CambioEnHistorial {
  id: number;
  cod_form: number;
  contexto_id: string;
  operacion: 'alta' | 'cambio' | 'baja';
  antes: Record<string, unknown> | null;
  despues: Record<string, unknown> | null;
  username: string;
  creado_en: string | null;
}

/** Los cuatro tipos, con la ayuda que se muestra en el formulario. */
export const TIPOS: readonly { valor: TipoDeContexto; etiqueta: string; ayuda: string }[] = [
  {
    valor: 'sinonimo',
    etiqueta: 'Sinónimo',
    ayuda: 'Lo que dice el usuario → las palabras que usa el catálogo («monto» → «importe»).',
  },
  {
    valor: 'termino',
    etiqueta: 'Término',
    ayuda: 'Frase de negocio del formulario; si lleva un campo, devuelve SOLO ese campo.',
  },
  {
    valor: 'regla',
    etiqueta: 'Regla',
    ayuda: 'Texto de negocio que viaja al prompt del formulario (no al usuario).',
  },
  {
    valor: 'asuncion',
    etiqueta: 'Asunción',
    ayuda: 'Supuesto del formulario que viaja al prompt, igual que una regla.',
  },
];

/** Los tipos que alimentan la búsqueda de campos; el resto va al prompt (RF-25). */
export const TIPOS_DE_TERMINO: readonly TipoDeContexto[] = ['sinonimo', 'termino'];

/** Límites que valida el backend: se comprueban aquí para no escribir algo que se va a rechazar. */
export const LARGO_MAXIMO_CLAVE = 120;
export const LARGO_MAXIMO_VALOR = 400;
export const PRIORIDAD_MINIMA = 0;
export const PRIORIDAD_MAXIMA = 1000;
export const PRIORIDAD_POR_DEFECTO = 100;
