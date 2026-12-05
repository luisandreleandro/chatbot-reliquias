import { provideHttpClient } from '@angular/common/http';
import {
  ApplicationConfig,
  provideBrowserGlobalErrorListeners,
  provideZonelessChangeDetection,
} from '@angular/core';

/**
 * Configuración de la aplicación.
 *
 * `provideHttpClient()` es lo único que se añade al esqueleto del CLI. **No** se registra un
 * interceptor de token a propósito: la demo pide el token a mano para poder probarla sola; en la
 * aplicación real, el interceptor que ya usa el portal es el sitio natural para adjuntarlo.
 *
 * La app es *zoneless* (`provideZonelessChangeDetection`): todo el estado vive en signals, así que
 * no hace falta `zone.js` ni `NgZone` — ni siquiera cuando el `fetch` del SSE actualiza mensajes
 * desde fuera de Angular.
 */
export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    provideZonelessChangeDetection(),
    provideHttpClient(),
  ],
};
