import { ChangeDetectionStrategy, Component } from '@angular/core';

import { ChatWidget } from './chat/chat-widget';

/**
 * Raíz de la demo.
 *
 * La aplicación **es** el widget. En el portal esto no sería la raíz, sino un componente más
 * colocado en el layout (por ejemplo, junto a la barra inferior).
 */
@Component({
  selector: 'app-root',
  imports: [ChatWidget],
  templateUrl: './app.html',
  styleUrl: './app.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class App {}
