# Programación de turnos y envío de Excel

## Actualizar la web

1. Incorpore los archivos del ZIP al proyecto web. Conserve sus variables de entorno y su base de datos actual.
2. Ejecute `python manage.py migrate --noinput`. La migración `operations.0015` habilita el motivo y la comparación con la configuración base de las programaciones. Los recorridos históricos se conservan.
3. Si prueba en local, inicie con `python manage.py runserver`. En Railway, verifique que el comando de predespliegue aplique la migración. La app móvil 1.3 instalada sigue funcionando: no requiere un APK nuevo para este ajuste.

## Configurar la asignación base

En **Conductores → Configurar**, marque las placas del conductor y elija la ruta de cada una en **Rutas por placa**. Si la placa no tiene una ruta y marcó una sola ruta base, se propone esa ruta. Si tiene varias rutas, elija la correspondiente a cada placa. Al guardar, la ruta queda en el registro del vehículo y en la ficha del conductor, y puede usarse en Programaciones.

Si cambia la configuración base de una placa, revise si ya tenía turnos futuros preparados. El cambio de ficha no modifica esas programaciones.

## Cargar el plan

1. Entre como **Administrador** o **Supervisor**. Abra **Programaciones → Planificar turnos**. La fecha inicial es mañana, según la hora de Colombia. Puede cambiarla.
2. En **Asignación 1**, elija el turno, el producto y el conductor o la placa. Si el conductor tiene una sola placa disponible, se completa la asignación. El selector indica por qué un conductor no está disponible.
3. Busque y agregue los productores uno a uno, o pulse **Seleccionar todos los disponibles**. Al agregar productores, seleccione para cada uno la ruta que le corresponde entre las rutas del turno. Un productor puede tener distintos lugares de recolección y rutas en diferentes programaciones; esta selección no modifica su ficha.
4. Pulse **Agregar otra asignación** para repetir la operación con otro conductor y placa. La ruta se puede repetir. El conductor y la placa no pueden repetirse dentro del mismo turno y fecha. El productor se reserva por turno y producto. Cambiar de turno o cancelar la fila libera sus recursos según corresponda.
5. Revise el resumen y pulse **Guardar y enviar Excel**. Si solo quiere guardar, desmarque el envío. Se guarda el lote completo; si hay un conflicto, se muestran las filas que debe ajustar.

Si hay un reemplazo, marque **Cambiar ruta o placa solo para este turno**. Seleccione la ruta y la placa activas e indique el motivo. La placa debe tener una ruta base activa registrada. El sistema compara las rutas y las placas base con la asignación del día y registra la diferencia en el detalle, el historial y la columna **Observaciones** del Excel, incluido el que se envía por correo. La configuración de **Conductores** y **Vehículos** permanece igual: el ajuste se aplica solo a ese turno.

En **Programaciones** puede filtrar fechas, turno y producto. **Excel de mañana** o **Descargar Excel del día** exportan la fecha completa en dos tablas con filtros:

- **Programación:** una fila por asignación, con conductor, placa, ruta, turno, producto, cantidad de productores, estado y observaciones.
- **Productores:** una fila por visita, vinculada a su número de asignación. Esta hoja contiene la lista completa de productores.

Las asignaciones canceladas figuran como **Cancelada** para informar el cambio. Si el Excel o la web muestran **Revisar vínculos**, corrija la relación entre placa, ruta y conductor; mientras tanto, ese turno no está disponible en la app. El PDF y el historial individual de una asignación siguen disponibles.

## Si no puede asignar un conductor

- **Sin placa activa vinculada:** en **Maestros → Vehículos → Editar**, asigne el usuario conductor y compruebe que la placa esté activa. El nombre escrito en la ficha del vehículo como texto no sustituye al campo **Usuario conductor asignado**.
- **Placa sin ruta activa:** seleccione la ruta en la ficha del vehículo. Si la placa ya pertenece al conductor, no tiene ruta y su ficha tiene una sola ruta activa, el planificador la ofrece a los usuarios con permiso de edición en Vehículos. Al marcar la confirmación y guardar la programación, también se guarda ese vínculo. Si tiene más de una ruta, defina la correcta en la ficha del vehículo.
- **Reservado:** use otro turno o cambie la programación existente de esa fecha. Una ruta puede repetirse con otra placa y otro conductor.
- **El conductor no aparece:** compruebe que su usuario esté activo y tenga rol **Conductor** o **Recolector**. El nombre de un grupo no cambia el rol operativo.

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
