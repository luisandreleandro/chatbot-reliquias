# OBJETIVO
Ajustar el componente existente `FormularioNuevoComponent` (formulario dinámico, código 1092
"Registro de Comprobantes") para integrar la **validación automática SUNAT** del Proyecto 2.
El renderizador actual ya funciona: **no se reescribe ni se reestructura**. Solo se añade una
rama de renderizado, un componente hijo, un estado y una guarda de guardado.

# PRINCIPIO RECTOR
El formulario se sigue construyendo desde el payload (`item.cabecera → grupo → campos`).
La validación **no crea campos nuevos**: sustituye el comportamiento del campo
`CALCULATED` cuyo `servicioUrl` apunta a `/api/sunat/validezcpe/…` (campo
`CONSULTADEVALIDEZCPESUNAT`). Los otros dos `CALCULATED`
(`RESPUESTADEVALIDEZCPESUNAT`, `ESTADODECONTRIBUYENTESUNAT`) se siguen renderizando como
inputs readonly y pasan a ser la **evidencia** del veredicto.

# 1. MODELO (nuevo archivo `models/validacion-demo.model.ts`)
```ts
export type VeredictoDemo =
  | 'SIN_EVALUAR' | 'VALIDANDO' | 'CONFORME' | 'NO_CONFORME' | 'INDETERMINADO';

export interface MotivoDemo {
  codigo: string; descripcion: string; campo?: string;
  severidad: 'BLOQUEANTE' | 'ADVERTENCIA';
}

export interface ValidacionDemo {
  veredicto: VeredictoDemo;
  motivos: MotivoDemo[];
  respuestaCpe: string;
  estadoContribuyente: string;
  validadoEn: string | null;
  origen: 'SERVIDOR' | 'AGENTE';
  intentos: number;
  marcaPendiente: boolean;
  puedeContabilizar: boolean;
}
```

# 2. COMPONENTE HIJO `BannerValidacionComponent`
Crear `banner-validacion/banner-validacion.component.{ts,html,css}` con
`standalone: true` e importarlo en el `imports` del NgModule que declara
`FormularioNuevoComponent`.

```ts
@Input() validacion: ValidacionDemo | null = null;
@Output() verDetalle = new EventEmitter<void>();
```

Plantilla: un `div` con clases Bootstrap de alerta según estado, icono Material y `aria-live="polite"`.
`min-height: 72px` para evitar saltos de layout.

| `veredicto` | Clase | Icono | Texto |
|---|---|---|---|
| `null` / `SIN_EVALUAR` | `alert-secondary` | `info` | "Sin evaluar — se validará al adjuntar el XML" |
| `VALIDANDO` | `alert-primary` | `autorenew` (girando) | "Validando el comprobante con SUNAT…" |
| `CONFORME` | `alert-success` | `check_circle` | "Comprobante válido · CPE ACEPTADO · Contribuyente ACTIVO" + "Validado {{validadoEn}} · origen: {{origen}}" |
| `NO_CONFORME` | `alert-danger` | `cancel` | "**No se registrará el comprobante**" + "Motivo: {{motivo.descripcion}} ({{motivo.codigo}})" + "Corrige: {{motivo.campo}}" + botón `Ver detalle` que emite `verDetalle` |
| `INDETERMINADO` | `alert-warning` | `warning` | "Registrado con validación pendiente — el servicio de SUNAT no respondió" + "Se reintentará automáticamente (1, 5, 30 min)" + "Contabilidad no podrá cerrarlo hasta validarlo" |

# 3. ESTADO Y DETECCIÓN EN `FormularioNuevoComponent`
Añadir, sin tocar el resto de la clase:

```ts
/** Demo estática: la validación se simula, no se llama al servicio externo. */
private readonly DEMO_VALIDACION = true;

validacion: ValidacionDemo | null = null;

/** ¿Es el campo calculado que dispara la validación SUNAT? (único con servicioUrl validezcpe) */
esCampoValidacionCpe(campo: IFormCampo): boolean {
  return this.DEMO_VALIDACION
    && campo.tipoDato === 'CALCULATED'
    && /\/api\/sunat\/validezcpe\//i.test(campo.servicioUrl ?? '');
}

/** El formulario es de comprobante si el payload declara ese campo. */
get esFormularioComprobante(): boolean {
  return Array.from(this.campoPorCodigoMap.values()).some(c => this.esCampoValidacionCpe(c));
}

puedeGuardar(): boolean {
  const v = this.validacion?.veredicto;
  return v !== 'VALIDANDO' && v !== 'NO_CONFORME';
}
```

# 4. INTEGRACIÓN EN LA PLANTILLA (`formulario-nuevo.component.html`)
El bucle `*ngFor="let campo of grupo.campos"` ya contiene varias `<tr>` hermanas por campo.
Añadir **una más** y excluir al campo del render normal.

**En la sección CABECERA** (y repetir idéntico en la sección PIE, para no romper la
genericidad del componente):

```html
<!-- NUEVA: banner de validación SUNAT en lugar del campo con botón -->
<tr *ngIf="esCampoValidacionCpe(campo) && visibilidadReactivaMap[campo.codCampo] !== false"
    class="campo-row validacion-row">
  <td colspan="2" class="campo-valor">
    <app-banner-validacion [validacion]="validacion"
                           (verDetalle)="abrirDetalleValidacion()">
    </app-banner-validacion>
  </td>
</tr>
```

Y en la `<tr class="campo-row">` existente, añadir la exclusión:

```html
*ngIf="campo.visible && campo.activo && campo.tipoDato !== 'SUBFORM'
       && visibilidadReactivaMap[campo.codCampo] !== false
       && !esCampoValidacionCpe(campo)"
```

Requisitos de esta integración:
- El banner **hereda la visibilidad reactiva**: si el usuario cambia `Tipo de comprobante`
  a un valor distinto de `91`, el bloque desaparece, exactamente como hoy ocurre con los
  campos SUNAT.
- El botón de lupa de ese campo **nunca se renderiza**.
- Los campos `RESPUESTADEVALIDEZCPESUNAT` y `ESTADODECONTRIBUYENTESUNAT` siguen visibles
  como `input readonly`; su valor lo escribe el flujo del punto 5.

# 5. SIMULACIÓN DEL FLUJO (demo)
En `ejecutarLlamadaServicioArchivo(campo)`, **antes** de cualquier llamada HTTP:

```ts
if (this.DEMO_VALIDACION && /\/api\/sunat\/xml\//i.test(campo.servicioUrl ?? '')) {
  this.simularValidacion('CONFORME');   // el chip de demo puede cambiar este valor
  return;
}
```

```ts
simularValidacion(resultado: 'CONFORME' | 'NO_CONFORME' | 'INDETERMINADO'): void {
  this.validacion = {
    veredicto: 'VALIDANDO', motivos: [], respuestaCpe: '', estadoContribuyente: '',
    validadoEn: null, origen: 'SERVIDOR', intentos: 1, marcaPendiente: false,
    puedeContabilizar: false
  };
  setTimeout(() => {
    this.validacion = this.fixtureValidacion(resultado);
    this.volcarEvidenciaEnFormulario();
  }, 1500);
}
```

```ts
/** Escribe la evidencia en los dos campos CALCULATED readonly. */
private volcarEvidenciaEnFormulario(): void {
  if (!this.validacion) return;
  const escribir = (nombreCampo: string, valor: string) => {
    const campo = Array.from(this.campoPorCodigoMap.values())
      .find(c => c.nombre === nombreCampo);
    if (!campo) return;
    const grupoKey = this.campoGrupoMap.get(campo.codCampo);
    if (!grupoKey) return;
    this.form.get(`${grupoKey}.${campo.nombre}`)?.setValue(valor, { emitEvent: false });
  };
  escribir('RESPUESTADEVALIDEZCPESUNAT', this.validacion.respuestaCpe);
  escribir('ESTADODECONTRIBUYENTESUNAT', this.validacion.estadoContribuyente);
}
```

Fixtures obligatorios en `validacion-demo.fixtures.ts`:
- `CONFORME` → `respuestaCpe: 'ACEPTADO'`, `estadoContribuyente: 'ACTIVO'`, `puedeContabilizar: true`
- `NO_CONFORME` → `respuestaCpe: 'NO ACEPTADO'`, `estadoContribuyente: 'ACTIVO'`,
  `motivos: [{ codigo: 'CPE_NO_ACEPTADO', descripcion: 'CPE NO ACEPTADO (código 2326)',
  campo: 'Número de comprobante', severidad: 'BLOQUEANTE' }]`, `puedeContabilizar: false`
- `INDETERMINADO` → `respuestaCpe: 'ERROR DEL SERVICIO SUNAT'`,
  `estadoContribuyente: 'ERROR DEL SERVICIO SUNAT'`, `marcaPendiente: true`,
  `puedeContabilizar: false`

# 6. BLOQUEO DEL GUARDADO
Al inicio de `guardarFormularioFinal()`, antes de cualquier validación de `form`:

```ts
if (this.esFormularioComprobante && !this.puedeGuardar()) {
  const motivo = this.validacion?.motivos?.[0];
  this.toastrService.error(
    motivo?.campo
      ? `No se puede registrar: corrige "${motivo.campo}".`
      : 'No se puede registrar: la validación SUNAT no fue conforme.',
    'Validación SUNAT'
  );
  return;
}
```

Y en la plantilla, el botón Guardar:
```html
<button type="button" class="btn btn-primary d-flex align-items-center gap-2"
        [disabled]="!puedeGuardar()"
        [title]="puedeGuardar() ? '' : 'Corrige los motivos indicados para continuar'"
        (click)="guardarFormularioFinal()">
```

# 7. BARRA DE DEMOSTRACIÓN (solo si `DEMO_VALIDACION` es true)
Bloque fijo inferior derecho, discreto, con:
- Cinco chips: `Sin evaluar · Validando · Conforme · No conforme · Indeterminado`
  (`(click)="forzarEstadoDemo('CONFORME')"`).
- Botón "Adjuntar XML (demo)" que llama a `simularValidacion('CONFORME')`.
- Texto "Modo demostración" y contador de validaciones de la sesión.

`forzarEstadoDemo` asigna el fixture correspondiente **sin** el retardo de 1,5 s y llama a
`volcarEvidenciaEnFormulario()`.

# 8. ESTILOS
Añadir a `formulario-nuevo.component.css` únicamente:
- `.validacion-row .campo-valor { padding: 8px 12px; }`
- `.validacion-banner { min-height: 72px; display: flex; align-items: center; gap: 12px; }`
- `.validacion-spinner { animation: girar 1s linear infinite; }`

No modificar estilos existentes del formulario.

# 9. I18N
Añadir las claves nuevas bajo `modules.registro.formularios.validacion.*` en el archivo de
español y consumirlas con el pipe `translate`. Si el archivo no está accesible, usar texto
literal en español y dejar `// TODO i18n`.

# PROHIBIDO
- Reescribir el renderizador, `buildForm`, `crearCombos`, `registrarDependencias`,
  `registrarServiciosUrl` ni la lógica de subformularios.
- Cambiar el orden, las etiquetas o los tipos de los campos del payload.
- Añadir campos, secciones o estados distintos de los cinco definidos.
- Realizar peticiones HTTP para la validación en modo demo.
- Mostrar el botón de lupa del campo de validación.
- Modificar el payload que se envía al guardar.
- Crear una pantalla de formulario paralela.

# CRITERIO DE ACEPTACIÓN
1. El formulario se ve exactamente igual que hoy, salvo el bloque SUNAT.
2. Con `Tipo de comprobante = Factura (91)` aparece el banner y desaparece el botón de lupa.
3. Con cualquier otro tipo, el banner y los campos SUNAT se ocultan igual que hoy
   (reactividad por `codCampoRef` intacta).
4. Los cinco estados se representan con su texto, color e icono.
5. `CONFORME` habilita Guardar; `NO_CONFORME` y `VALIDANDO` lo bloquean también a nivel de
   método, con `toastr`.
6. Los campos `RESPUESTADEVALIDEZCPESUNAT` y `ESTADODECONTRIBUYENTESUNAT` muestran
   `ACEPTADO/ACTIVO`, `NO ACEPTADO/ACTIVO` o `ERROR DEL SERVICIO SUNAT` según el estado.
7. Subir el XML lanza la secuencia `SIN_EVALUAR → VALIDANDO (1,5 s) → CONFORME`.
8. La barra de demo permite recorrer los cinco estados sin recargar la página.
9. No hay peticiones de red al servicio de SUNAT durante la demo.
10. El resto del formulario (combos, dependencias, subformularios, comentarios) sigue
    funcionando sin cambios.
