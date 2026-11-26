# Programación de turnos y envío de Excel

## Actualizar la web

1. Incorpore los archivos del ZIP al proyecto web. Conserve sus variables de entorno y su base de datos actual. Planifique el cambio después de cerrar y sincronizar los recorridos que estén en curso.
2. Ejecute `python manage.py migrate --noinput`. `accounts.0005` crea las reglas por módulo; `operations.0014` enlaza los nuevos recorridos con su programación. Los recorridos históricos se conservan.
3. Si prueba en local, inicie con `python manage.py runserver`. Railway ejecuta las migraciones desde el comando de predespliegue existente. Despliegue la web primero y luego distribuya la app móvil 1.3.

## Cargar el plan

1. Entre como **Administrador** o **Supervisor**. Abra **Programaciones → Planificar turnos**. La fecha inicial es mañana, según la hora de Colombia. Puede cambiarla.
2. En **Asignación 1**, elija el turno, producto y una placa vinculada. La placa fija la ruta y su conductor. También puede partir del conductor y elegir entre sus placas compatibles. Si falta un vínculo, corríjalo en **Vehículos** con anticipación.
3. Agregue los productores uno a uno o pulse **Agregar sugeridos**. Active **Ver también otros productores disponibles** para seleccionar un productor adicional que pueda entregar el producto de ese turno. Esto no cambia su ficha ni las asignaciones de referencia del conductor.
4. Pulse **Agregar otra asignación** para repetir la operación con otro conductor y placa. La ruta se puede repetir. El conductor y la placa no pueden repetirse dentro del mismo turno y fecha. El productor se reserva por turno y producto. Cambiar de turno o cancelar la fila libera sus recursos según corresponda.
5. Revise el resumen y pulse **Guardar y enviar Excel**. Si solo quiere guardar, desmarque el envío. Se guarda el lote completo; si hay un conflicto, se muestran las filas que debe ajustar.

En **Programaciones** puede filtrar fechas, turno y producto. **Excel de mañana** o **Descargar Excel del día** exportan la fecha completa en dos tablas con filtros:

- **Programación:** una fila por asignación, con conductor, placa, ruta, turno, producto, cantidad de productores, estado y observaciones.
- **Productores:** una fila por visita, vinculada a su número de asignación. Esta hoja contiene la lista completa de productores.

Las asignaciones canceladas figuran como **Cancelada** para informar el cambio. Si el Excel o la web muestran **Revisar vínculos**, corrija la relación entre placa, ruta y conductor; mientras tanto, ese turno no está disponible en la app. El PDF y el historial individual de una asignación siguen disponibles.

## Probar el flujo

1. Cree una ruta con dos placas y dos conductores distintos. Guarde dos asignaciones para la misma ruta. Verifique que la fecha y las placas aparezcan en el Excel.
2. Entre en el móvil con cada conductor. Sincronice. Solo podrá iniciar sus propios turnos de hoy y verá los futuros en consulta. Si hoy no tiene programación, podrá sincronizar pendientes y consultar el historial, sin iniciar ni capturar recolecciones nuevas.
3. Envíe la inspección de la placa, inicie en línea, capture un recibido y haga el cierre. Confirme que la programación figure como cumplida. La supervisión puede reabrir el mismo recorrido si corresponde.
4. En **Django Admin → Grupos**, cree un grupo con **Inspecciones vehiculares → Solo consulta**. Asigne un usuario de prueba y compruebe que puede consultar inspecciones. Use **Django Admin → Usuarios → Descargar permisos Excel** para revisar su nivel efectivo.

Generación Android desde el proyecto móvil actualizado:

```bash
npm ci
npx eas-cli@latest build --platform android --profile preview
```

Use el mismo proyecto y firma de las versiones anteriores. Instale la actualización sobre el APK existente, después de sincronizar el equipo. Haga una impresión de prueba, apague y encienda la impresora y compruebe que la app se reconecte al equipo guardado.

## Configurar el correo

El envío usa el transporte de correo ya configurado en el proyecto. En las variables del servicio web de Railway puede indicar:

```dotenv
SCHEDULE_NOTIFICATION_EMAILS=despacho@tu-dominio.com,operaciones@tu-dominio.com
```

Reemplace las direcciones de ejemplo. Si esta variable queda vacía, se usa `OPERATIONS_NOTIFICATION_EMAILS`. No se usa la lista de contabilidad como alternativa. El correo se intenta después de guardar y adjunta **un solo XLSX** de toda la fecha, con las asignaciones anteriores y las nuevas.

Si el proveedor no acepta el mensaje, el adjunto queda pendiente y la programación permanece guardada. La tarea existente de Railway vuelve a intentarlo mediante `python manage.py process_notifications`; configure las mismas variables de correo en ese servicio si lo usa. En **Programaciones**, el botón **Enviar Excel por correo** permite publicar de nuevo el consolidado. Si modifica una asignación, reenvíe el plan actualizado para comunicar el cambio.

Para una prueba local sin entregar correo use `DJANGO_EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend`. Para probar entrega real, configure primero el transporte y una dirección de prueba autorizada.
