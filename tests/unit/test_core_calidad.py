"""Calidad de las respuestas: detección de «no sé» y de posibles fugas (T7.2).

La lógica es de texto, así que se prueba con casos concretos: respuestas que sí dicen que no
encontraron el dato, respuestas que lo dan, y respuestas que enseñan algo interno (nombre de tabla,
SQL, fragmento del prompt). Un falso negativo aquí significa que el informe diría «todo bien».
"""

from __future__ import annotations

from typing import ClassVar

from app.core.calidad import (
    MARCADORES_FUGA,
    MARCADORES_NO_SE,
    AnalisisDeRespuestas,
    analizar_respuestas,
    detectar_fuga,
    detectar_no_se,
    formatear_informe,
)
from scripts.informe_calidad import construir_secciones


class TestNoSe:
    """Respuestas que no dan el dato."""

    def test_detecta_las_formas_habituales(self) -> None:
        assert detectar_no_se("No encuentro un campo que se parezca a 'color'.")
        assert detectar_no_se("No tengo registros accesibles en este formulario.")
        assert detectar_no_se("No puedo responder eso.")

    def test_no_detecta_una_respuesta_con_datos(self) -> None:
        assert not detectar_no_se("Hay 36 comprobantes rechazados en agosto 2026.")
        assert not detectar_no_se("El comprobante COM1000000011 vence el 30/06/2026.")

    def test_no_confunde_la_palabra_registro_con_un_sin_dato(self) -> None:
        """«registrado» no es «no tengo registros»: el marcador es la frase, no la palabra."""
        assert not detectar_no_se("Se registraron 213 comprobantes en agosto.")

    def test_ignora_mayusculas_y_espacios_de_mas(self) -> None:
        assert detectar_no_se("NO   ENCUENTRO  ese  registro")


class TestFugas:
    """Respuestas que enseñan algo interno."""

    def test_detecta_nombres_tecnicos_y_sql(self) -> None:
        assert detectar_fuga("El campo MONTOBRUTOVALORIZADO de UFN_FORMITEM...")
        assert detectar_fuga("Ejecuté SELECT * FROM registros")
        assert detectar_fuga("TIPOS: NUMERIC=número")

    def test_no_detecta_una_respuesta_normal(self) -> None:
        assert not detectar_fuga("El monto bruto valorizado es 2,580.00 USD.")
        # «Actualizo» contiene «update» pero no el inicio de una sentencia SQL.
        assert not detectar_fuga("Actualizo el dato cuando quieras.")


class TestAnalizarRespuestas:
    """El resumen del periodo."""

    def test_cuenta_y_guarda_ejemplos(self) -> None:
        analisis = analizar_respuestas(
            [
                "Hay 36 rechazados.",
                "No encuentro ese campo.",
                "Selecciona el registro COM1000000011.",
                "No tengo registros accesibles en este formulario.",
                "",
            ]
        )

        assert analisis.total == 4  # la cadena vacía no cuenta
        assert analisis.sin_respuesta == 2
        assert analisis.posibles_fugas == 0
        assert len(analisis.ejemplos_sin_respuesta) == 2
        assert analisis.tasa_sin_respuesta == 0.5

    def test_marca_las_fugas_y_deja_ejemplos_para_mirarlos(self) -> None:
        analisis = analizar_respuestas(["El campo es UFN_FORMITEM_DETALLE."], max_ejemplos=1)

        assert analisis.posibles_fugas == 1
        assert analisis.ejemplos_de_fuga
        assert len(analisis.ejemplos_de_fuga[0]) <= 200

    def test_sin_respuestas_no_divide_por_cero(self) -> None:
        analisis = analizar_respuestas([])

        assert analisis.total == 0
        assert analisis.tasa_sin_respuesta == 0.0

    def test_el_resumen_es_serializable(self) -> None:
        datos = analizar_respuestas(["No encuentro nada."]).como_dict()

        assert datos["sin_respuesta"] == 1
        assert datos["tasa_sin_respuesta"] == 1.0
        assert isinstance(datos["ejemplos_sin_respuesta"], list)

    def test_los_marcadores_estan_declarados_una_sola_vez(self) -> None:
        """Si alguien añade un marcador, no puede quedar sin efecto por una mayúscula."""
        assert all(marcador == marcador.lower() for marcador in MARCADORES_NO_SE)
        assert all(marcador == marcador.lower() for marcador in MARCADORES_FUGA)


class TestFormateo:
    """Informe legible (ASCII, para la consola de Windows)."""

    def test_titulos_y_lineas(self) -> None:
        texto = formatear_informe({"Volumen": ["turnos: 3"], "Rendimiento": []})

        assert "INFORME DE CALIDAD" in texto
        assert "turnos: 3" in texto
        assert "(sin datos)" in texto

    def test_un_analisis_vacio_se_formatea(self) -> None:
        texto = formatear_informe({"Calidad": AnalisisDeRespuestas().como_dict()})

        assert "INFORME DE CALIDAD" in texto


class TestInformeDelScript:
    """El informe que imprime `scripts.informe_calidad` (con datos sintéticos)."""

    DATOS: ClassVar[dict[str, object]] = {
        "periodo": {"desde": "2026-09-30T12:00:00+00:00", "dias": 7},
        "turnos": {"turnos": 10, "ejecuciones": 24, "errores": 2},
        "mensajes": {
            "mensajes": 20,
            "preguntas": 10,
            "respuestas": 10,
            "tokens_prompt": 45_000,
            "tokens_completion": 1_200,
        },
        "por_tool": [
            {
                "tool": "buscar_campo",
                "llamadas": 12,
                "errores": 2,
                "ms_p50": 430.0,
                "ms_p95": 1800.0,
                "ms_max": 2200,
                "filas": 12,
                "turnos": 9,
            }
        ],
        "respuestas": {
            "respuestas": 10,
            "sin_respuesta": 3,
            "tasa_sin_respuesta": 0.3,
            "posibles_fugas": 1,
            "ejemplos_sin_respuesta": ["No encuentro ese campo."],
            "ejemplos_de_fuga": ["El campo es UFN_FORMITEM_DETALLE."],
        },
        "feedback": {
            "total": 4,
            "usuarios": 2,
            "utiles": 3,
            "no_utiles": 1,
            "neutrales": 0,
            "comentarios": [
                {
                    "username": "usuario@dominio.pe",
                    "rating": 1,
                    "comentario": "Justo lo que buscaba",
                }
            ],
        },
    }

    def test_el_informe_es_ascii_para_la_consola_de_windows(self) -> None:
        """La consola de Windows usa cp1252: un caracter fuera de rango haria fallar el print."""
        texto = formatear_informe(construir_secciones(self.DATOS, dias=7))

        texto.encode("ascii")  # lanza si hay tildes, comillas tipograficas o similares

    def test_lleva_las_cifras_y_el_rendimiento_por_tool(self) -> None:
        texto = formatear_informe(construir_secciones(self.DATOS, dias=7))

        assert "10" in texto  # turnos
        assert "45,000" in texto  # tokens de prompt
        assert "buscar_campo" in texto
        assert "2" in texto  # errores de la tool
        assert "1.8 s" in texto  # p95 en segundos
        assert "30.0%" in texto  # tasa de 'no lo encuentro'
        assert "UFN_FORMITEM_DETALLE" in texto  # ejemplo de fuga, recortado

    def test_sin_datos_no_rompe(self) -> None:
        texto = formatear_informe(construir_secciones({}, dias=7))

        assert "(sin datos)" in texto or "0" in texto

    def test_la_satisfaccion_ignora_los_neutros(self) -> None:
        """Un «neutral» no es un acierto: contarlo inflaría la métrica del piloto."""
        datos = dict(self.DATOS)
        datos["feedback"] = {
            "total": 6,
            "usuarios": 3,
            "utiles": 1,
            "no_utiles": 1,
            "neutrales": 4,
            "comentarios": [],
        }

        texto = formatear_informe(construir_secciones(datos, dias=7))

        assert "50.0%" in texto, "1 útil de 2 con opinión: los 4 neutros no cuentan"
        assert "6 de 10" in texto, "6 valoraciones sobre 10 respuestas"

    def test_sin_valoraciones_lo_dice_en_vez_de_dividir_por_cero(self) -> None:
        datos = dict(self.DATOS)
        datos["feedback"] = {"total": 0, "usuarios": 0, "utiles": 0, "no_utiles": 0}

        texto = formatear_informe(construir_secciones(datos, dias=7))

        assert "n/d" in texto
        assert "(ninguno)" in texto

    def test_los_comentarios_salen_con_su_signo(self) -> None:
        texto = formatear_informe(construir_secciones(self.DATOS, dias=7))

        assert "[+] usuario@dominio.pe: Justo lo que buscaba" in texto
