# UBALAC 1.4 · Actualización operativa
**VillaTech · Ing. Alex Nocua**

## Cómo actualizar

1. Haga un respaldo verificable de PostgreSQL. Pruebe sobre una copia y guarde la revisión actual del repositorio. Los paquetes contienen código completo y archivos de ejemplo, sin bases de datos ni credenciales.
2. Copie el contenido de **UBALAC_Web_1_4/** a la raíz de su repo web (donde está `manage.py`). Conserve las variables de Railway. Revise el diff y publique primero Web/API. En Railway, `railway.json` valida las variables de correo y luego ejecuta las migraciones en el paso de despliegue. Para prueba local use `python manage.py migrate --settings=config.settings.local`, `python manage.py check --settings=config.settings.local` y `python manage.py runserver --settings=config.settings.local`. Las migraciones son aditivas y conservan los códigos históricos DAY/NIGHT con etiquetas Turno AM/PM.
3. Compile e instale el APK móvil 1.4 sin desinstalar la versión anterior. Debe usar la misma firma para que Android actualice conservando los pendientes. Antes de introducir turnos multirruta o nuevos productos de suero, actualice a sus conductores y confirme que sincronizaron. La app anterior no interpreta el detalle multirruta.
4. Piloto: use una placa con y otra sin kilometraje; programe AM y PM con la misma placa; confirme el bloqueo, reutilización de inspección y cierre; haga un turno de suero con varios productos y dos recolecciones del mismo producto; pruebe vigencia de precio y exporte un cierre. Pruebe el ticket real en la impresora de 58 mm.

## Impactos, validaciones y casos borde

| Flujo | Base de datos/API | Web y móvil |
|---|---|---|
| Productores | Solicitud duradera por UUID. Estado de revisión separado de correo, motivo y vínculo al maestro. | Conductores registran y consultan. Personal autorizado aprueba y crea o vincula, devuelve para completar o rechaza. Documento requerido salvo cuantías menores; si existe, vincúlelo expresamente. Un fallo de correo no pierde solicitudes. |
| Excel | Conserva el número original de fila y la posición del encabezado en el XLSX. Transacción del libro de productores. | Por ejemplo: `Productores · Fila 3 · columna K`. Si hay errores, corrija el libro y súbalo de nuevo: no se aplican filas parciales. Para errores estructurales (hoja o encabezado ausente), se indica lo esperado. |
| Flota | `Vehicle.tracks_odometer`; valor histórico tomado al iniciar recorrido. Tanqueo e inspección aceptan NULL cuando no aplica; llegado conserva hora y lectura. | Vehículos: «Maneja kilometraje». La llegada se confirma desde recorrido y se muestra en inspecciones. Sin odómetro puede confirmar llegada sin lectura; con odómetro exige lectura compatible con inspección y tanqueos. En móvil la llegada requiere conexión. |
| Programación | Se conserva la ruta principal por compatibilidad; rutas adicionales y ruta por productor se guardan en el turno. Data histórica de las asignaciones se conserva como referencia. | Selección por checks y filtro de productor en Programaciones. El conductor no depende de placas o rutas predeterminadas. En multirruta cada productor necesita estar en una de las rutas elegidas (campo de ruta en su maestro). En planes de ruta única se admiten productores sin ruta previa. |
| AM/PM e inspecciones | La API valida la secuencia. No se inicia PM con AM asignado y sin cierre confirmado; si no hay AM o se canceló, se permite PM. Se evita reabrir AM si PM ya inició. | Una inspección apta por combinación de conductor, placa y fecha se reutiliza. Una placa diferente requiere otra. Novedades no críticas con observación permiten iniciar si el vehículo está apto. Fallas críticas mantienen el bloqueo. Exportar desde Inspecciones. La reapertura se solicita y autoriza sobre un turno concreto. |
| Suero | Productos con familia `WHEY`; migración identifica `suero` y códigos `suero-*`. Revise y clasifique manualmente cualquier otro código de suero. | Dentro de un turno de suero, el móvil permite cualquier producto activo de esa familia y varias capturas válidas del mismo proveedor. El reenvío de un UUID no crea otro recibido. Registros de leche conservan sus alertas. |
| Precios y cierre | Vigencia por productor/producto, rango inclusivo, tarifa y retenciones copiadas al publicar; excepción aprobada con motivo tiene precedencia. Sin precio programado aplica la valoración histórica existente, no el precio actual. | Informes → «Vigencias y cierres». Solo se cierran periodos pasados; bloquea recibidos sin precio, pendientes de sincronización conocidos, alertas de leche y báscula abierta cuando existe. Excel inmutable con Resumen, Detalle y Retenciones. Los registros tardíos quedan fuera del cierre ya emitido y requieren conciliación posterior. El flujo de cierre rectificatorio no está automatizado en esta edición. |

El dashboard, la liquidación y el cierre usan la misma fórmula de bruto, deducciones, adiciones y neto. Se conserva la asignación proporcional de báscula que ya usa UBALAC una vez validada. El cierre no cambia cuando se modifica un parámetro fiscal o un maestro; no recree un periodo solapado para rectificarlo.

## Correo en Railway

Use `.env.railway.smtp.example` como guía para el servicio web en Railway Pro o superior. Agregue `DJANGO_EMAIL_HOST_PASSWORD` directamente en Variables, como secreto con la contraseña de aplicación de la cuenta remitente. `ACCOUNTING_NOTIFICATION_EMAILS` recibe solicitudes de productores y `OPERATIONS_NOTIFICATION_EMAILS` las de reapertura. No añada esa contraseña al código, al APK ni al ZIP. En un plan sin SMTP, conserve la variante Resend indicada en `.env.railway.example`. Si hay un servicio Cron de avisos, configure también el transporte allí. Pruebe ambos flujos en el entorno piloto, además de ejecutar `python manage.py check_notifications --send-test`.

## Orden recomendado del piloto

1. Web/API y migraciones en prueba con copia de datos.
2. Verificar maestros (familia de producto, placas con odómetro, rutas de productores) y bandeja de altas.
3. Instalar app actualizada, comprobar sincronización de pendientes y hacer un piloto de AM/PM y suero.
4. Reconcilie el dashboard con el Excel histórico sobre un periodo de prueba. Luego habilite la operación diaria.
