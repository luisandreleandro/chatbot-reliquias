import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  OnDestroy,
  effect,
  input,
  viewChild,
} from '@angular/core';
import {
  ArcElement,
  BarController,
  BarElement,
  CategoryScale,
  Chart,
  Legend,
  LineController,
  LineElement,
  LinearScale,
  PieController,
  PointElement,
  Tooltip,
  type ChartConfiguration,
  type ChartType,
} from 'chart.js';

import { Grafico } from './chat.models';

/**
 * Solo lo que se dibuja: tres tipos de gráfico, dos escalas, leyenda y *tooltip*.
 *
 * Se registran a mano en vez de `...registerables` porque el widget va **dentro del portal** y no
 * puede permitirse cargar media librería de gráficos: con el registro completo el paquete pasa de
 * ~238 kB a ~446 kB (medido), y así se queda en lo imprescindible. Si algún día se añade un tipo de
 * gráfico nuevo, hay que registrar su controlador aquí (y la prueba de tipos dirá cuál falta).
 */
Chart.register(
  BarController,
  LineController,
  PieController,
  ArcElement,
  BarElement,
  LineElement,
  PointElement,
  CategoryScale,
  LinearScale,
  Tooltip,
  Legend,
);

/**
 * Dibuja un gráfico **en el cliente** a partir del objeto que manda el servidor (T9.18).
 *
 * El servidor no manda una imagen para pintar en pantalla: manda `{tipo, titulo, series}` y aquí se
 * convierte en la configuración de Chart.js. Así el gráfico se ve nítido en cualquier pantalla y el
 * servidor no gasta tiempo renderizando algo que el navegador sabe dibujar.
 *
 * El componente es tonto a propósito: no calcula, no ordena y no completa series. Si las cifras no
 * cuadran con la respuesta, el fallo está en el servidor y hay que verlo ahí (la lección de D84: una
 * cifra que no se sostiene es peor que no darla).
 */
@Component({
  selector: 'ff-grafico',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <figure class="ff-grafico">
      @if (grafico().titulo) {
        <figcaption class="ff-grafico__titulo">{{ grafico().titulo }}</figcaption>
      }
      <div class="ff-grafico__lienzo">
        <canvas #lienzo></canvas>
      </div>
    </figure>
  `,
  styles: [
    `
      .ff-grafico {
        margin: 0.5rem 0 0;
      }
      .ff-grafico__titulo {
        font-size: 0.85rem;
        font-weight: 600;
        margin-bottom: 0.25rem;
        color: #1f2d3d;
      }
      /* Chart.js necesita un lienzo con tamaño: el alto lo pone el contenedor (con leyenda, más). */
      .ff-grafico__lienzo {
        height: 250px;
        position: relative;
      }
    `,
  ],
})
export class GraficoComponent implements OnDestroy {
  /** Gráfico a pintar (viene del mensaje; el componente no pide nada por su cuenta). */
  readonly grafico = input.required<Grafico>();

  private readonly lienzo = viewChild.required<ElementRef<HTMLCanvasElement>>('lienzo');
  private instancia: Chart | null = null;

  constructor() {
    effect(() => {
      const datos = this.grafico();
      this.pintar(this.lienzo().nativeElement, datos);
    });
  }

  ngOnDestroy(): void {
    this.destruir();
  }

  private pintar(canvas: HTMLCanvasElement, grafico: Grafico): void {
    this.destruir();
    try {
      this.instancia = new Chart(canvas, configuracionDeChart(grafico));
    } catch {
      // Un gráfico que no se puede dibujar no puede tumbar la conversación: el texto (y el PNG
      // descargable, si lo hay) siguen ahí.
      this.instancia = null;
    }
  }

  private destruir(): void {
    this.instancia?.destroy();
    this.instancia = null;
  }
}

/**
 * Traduce el objeto del servidor a la configuración de Chart.js.
 *
 * Se exporta para poder probarla sin navegador: aquí están las decisiones (qué tipos se aceptan,
 * cómo se juntan varias series, qué se hace con una serie vacía).
 */
export function configuracionDeChart(grafico: Grafico): ChartConfiguration {
  const tipo = tipoValido(grafico.tipo);
  const series = (grafico.series ?? []).filter((serie) => (serie.data ?? []).length > 0);
  // Las etiquetas son las de la primera serie: Chart.js comparte el eje de categorías entre series
  // (y las nuestras vienen alineadas porque salen del mismo reparto).
  const etiquetas = series[0]?.etiquetas ?? [];

  return {
    type: tipo,
    data: {
      labels: etiquetas,
      datasets: series.map((serie, indice) => ({
        label: serie.titulo || `Serie ${indice + 1}`,
        data: serie.data,
        // En una torta el color distingue **categorías** (los trozos), no series: con un solo color
        // el reparto era un círculo azul sin forma de saber qué trozo era cuál. En barras y líneas
        // el color distingue series (y con una sola, todas las barras del mismo color, como el PNG).
        backgroundColor: tipo === 'pie' ? PALETA : PALETA[indice % PALETA.length],
        borderColor: PALETA[indice % PALETA.length],
        borderWidth: tipo === 'line' ? 2 : 0,
        tension: 0.25,
      })),
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        // La leyenda es obligatoria cuando el color distingue categorías (torta) o cuando hay
        // varias series; en una barra de una serie sobra (el eje ya nombra cada barra).
        legend: { display: tipo === 'pie' || series.length > 1, position: 'bottom' },
        // El título se pinta en el HTML (figcaption): aquí sobra y duplicaría el texto.
        title: { display: false },
        tooltip: { enabled: true },
      },
      scales: tipo === 'pie' ? {} : { y: { beginAtZero: true, ticks: { precision: 0 } } },
    },
  };
}

/** Tipos que se aceptan del servidor: cualquier otra cosa se dibuja como barras. */
function tipoValido(tipo: string): ChartType {
  return tipo === 'pie' || tipo === 'line' || tipo === 'bar' ? tipo : 'bar';
}

/**
 * La **misma** paleta azul que usa el servidor para el PNG (D89): el mismo gráfico se ve igual en
 * los dos sitios. Son tonos derivados del mismo azul, del más oscuro al más claro.
 */
const PALETA = [
  '#2f4a6d',
  '#3e5f8a',
  '#5783bc',
  '#6a9cde',
  '#85b1ea',
  '#a0c5f7',
  '#b5d2f9',
  '#cadffb',
];
