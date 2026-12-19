# Dataset consolidado de informe v1 (Ene–Sep 2026)

Fuente única de datos: `GET /api/informes/consolidado` (dataset consolidado del lote vigente de ACTAS 2026). No se reimplementan fórmulas: se reutiliza el motor de indicadores (B1–B5).

La sección **Indicadores** no ofrece botón ni modal de exportación de informes. El dataset consolidado se conserva como fuente para el contexto del **Informe de gestión**, que mantiene su propia pestaña **Exportar** para generar el DOCX de gestión.

## Contenido del dataset
1. **Resumen ejecutivo** (universo consolidado): meta total, certificados (personas), complementaria, pendientes, avance global, efectividad global, brecha, conflictos, fuera de período.
2. **Desglose por categoría/nivel**: Educación Superior, Técnica Laboral, Articulación, Complementaria (meta, certificados, pendientes, avance, brecha, efectividad).
3. **Certificados por mes**: serie Ene–Sep desde `MES DE CERTIFICACIÓN` del consolidado.
4. **Causas de no certificación**: motivos normalizados, incidencias y aprendices únicos pendientes.
5. **Actas del consolidado**: número de acta, aprendices asociados y cruce con tabla `Act` cuando exista.

## Campos y fuentes
- Metadatos: `generated_at`, `periodo`, `source`, `import_id`, `file_name`, `advertencias`.
- Resumen: `resumen_ejecutivo.*` (derivado de `compute_indicadores_2026`).
- Categorías: `desglose_por_categoria` (= `metricas`).
- Mensual: `certificados_por_mes.meses`.
- Causas: `causas_no_certificacion.motivos`.
- Actas: `actas.items`.

## Verificación
Cubierto por `tests/test_informes_consolidado.py` y `tests/test_indicadores.py` (datos de prueba controlados). El endpoint responde 200 sin lote vigente (sin 500 ni cifras inventadas).
