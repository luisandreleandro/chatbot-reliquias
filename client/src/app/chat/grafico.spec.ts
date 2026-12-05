import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { Grafico } from './chat.models';
import { GraficoComponent, configuracionDeChart } from './grafico';

/**
 * El gráfico lo dibuja **el cliente** a partir del objeto del servidor (T9.18).
 *
 * Lo que se prueba aquí es la traducción: qué tipos se aceptan, cómo se juntan varias series y qué
 * pasa con una serie vacía. Es donde están las decisiones; el dibujado en sí lo hace Chart.js.
 */
describe('Gráfico del servidor (T9.18)', () => {
  const NO_CUMPLE: Grafico = {
    tipo: 'bar',
    titulo: 'NO CUMPLE por sección · CHV0000000002',
    series: [
      {
        titulo: 'NO CUMPLE',
        data: [2, 1, 0],
        etiquetas: ['COMPROMISOS SOCIALES', 'MEDIO AMBIENTE', 'SSO'],
      },
    ],
  };

  it('traduce tipo, título, cifras y etiquetas', () => {
    const configuracion = configuracionDeChart(NO_CUMPLE);

    expect(configuracion.type).toBe('bar');
    expect(configuracion.data.labels).toEqual([
      'COMPROMISOS SOCIALES',
      'MEDIO AMBIENTE',
      'SSO',
    ]);
    expect(configuracion.data.datasets.length).toBe(1);
    expect(configuracion.data.datasets[0].data).toEqual([2, 1, 0]);
    // Una sola serie no lleva leyenda: el título del gráfico ya dice qué se está mirando.
    expect(configuracion.options?.plugins?.legend?.display).toBe(false);
  });

  it('varias series: una por dataset, con leyenda y colores distintos', () => {
    const configuracion = configuracionDeChart({
      tipo: 'line',
      titulo: 'Comparación',
      series: [
        { titulo: 'Rechazados', data: [1, 2], etiquetas: ['Julio', 'Agosto'] },
        { titulo: 'Aceptados', data: [3, 4], etiquetas: ['Julio', 'Agosto'] },
      ],
    });

    expect(configuracion.type).toBe('line');
    expect(configuracion.data.datasets.map((serie) => serie.label)).toEqual([
      'Rechazados',
      'Aceptados',
    ]);
    expect(configuracion.options?.plugins?.legend?.display).toBe(true);
    expect(configuracion.data.datasets[0].backgroundColor).not.toBe(
      configuracion.data.datasets[1].backgroundColor,
    );
  });

  it('una torta no lleva ejes (y sí conserva sus etiquetas)', () => {
    const configuracion = configuracionDeChart({ ...NO_CUMPLE, tipo: 'pie' });

    expect(configuracion.type).toBe('pie');
    expect(configuracion.options?.scales).toEqual({});
    expect(configuracion.data.labels?.length).toBe(3);
  });

  it('la torta lleva un color por categoría y leyenda (medido mirando el gráfico)', () => {
    // La primera versión pintaba todas las categorías del mismo color y sin leyenda: el reparto era
    // un círculo azul del que no se podía saber qué trozo era cuál.
    const configuracion = configuracionDeChart({ ...NO_CUMPLE, tipo: 'pie' });

    // Chart.js reparte el array de colores entre los trozos (y lo repite si hay más trozos que
    // colores), así que lo que importa es que los tres primeros sean distintos.
    const colores = configuracion.data.datasets[0].backgroundColor as string[];
    expect(new Set(colores.slice(0, 3)).size).toBe(3);
    expect(configuracion.options?.plugins?.legend?.display).toBe(true);
  });

  it('un tipo que no se reconoce se dibuja como barras, no revienta', () => {
    expect(configuracionDeChart({ ...NO_CUMPLE, tipo: 'radar' }).type).toBe('bar');
  });

  it('una serie sin datos no se dibuja (ni deja el gráfico sin series)', () => {
    const configuracion = configuracionDeChart({
      tipo: 'bar',
      titulo: 'Vacía',
      series: [
        { titulo: 'sin datos', data: [], etiquetas: [] },
        { titulo: 'con datos', data: [5], etiquetas: ['A'] },
      ],
    });

    expect(configuracion.data.datasets.length).toBe(1);
    expect(configuracion.data.datasets[0].label).toBe('con datos');
  });

  it('el componente pinta un lienzo con el gráfico', async () => {
    TestBed.configureTestingModule({ providers: [provideZonelessChangeDetection()] });
    const fixture = TestBed.createComponent(GraficoComponent);
    fixture.componentRef.setInput('grafico', NO_CUMPLE);
    await fixture.whenStable();
    fixture.detectChanges();

    const lienzo = fixture.nativeElement.querySelector('canvas') as HTMLCanvasElement;
    expect(lienzo).toBeTruthy();
    expect(fixture.nativeElement.textContent).toContain('NO CUMPLE por sección');

    fixture.destroy();
  });
});
