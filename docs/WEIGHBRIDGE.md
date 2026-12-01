# Registro de litros reales de leche

## Flujo

1. El conductor sincroniza los recibidos y cierra el recorrido.
2. Laboratorio abre el recorrido en **Báscula** e ingresa directamente los litros reales de leche, fecha, tiquete, tolerancia y observaciones.
3. Al guardar, el registro queda incorporado automáticamente al dashboard y a los informes; no hay un paso separado de validación.
4. El sistema compara los litros de leche medidos con los recibidos confirmados de leche. Los litros de suero no se modifican.
5. Para conservar el detalle por productor, el ajuste real se distribuye proporcionalmente entre los recibidos de leche sin cambiar sus litros operativos originales.

## Correcciones e historial

Un registro guardado puede corregirse desde el mismo formulario. La corrección exige un motivo de al menos ocho caracteres y guarda una nueva revisión inalterable con los valores, responsable, fecha y motivo. El historial conserva las revisiones anteriores.

El registro exige un recorrido cerrado, litros de leche confirmados y ausencia de recibidos duplicados del mismo productor y producto. La tolerancia debe estar entre 0 y 100 %; una varianza fuera de la tolerancia se identifica como pérdida o ganancia.
