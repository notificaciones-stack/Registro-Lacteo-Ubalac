# Menú y perfiles de UBALAC

La barra lateral de la web vuelve a mostrar el icono, el nombre y la descripción de cada módulo. La clasificación es **Principal**, **Operación**, **Maestros** y **Administración**. Si el perfil solo tiene habilitadas las inspecciones o la fatiga, se muestra el bloque **SST / Recursos Humanos**. El menú del sitio abierto en un teléfono conserva la misma distribución.

Las secciones y enlaces se muestran según los permisos de la cuenta. Los accesos a Liquidaciones siguen dentro de las vistas por productor, y las solicitudes de productores mantienen su flujo actual.

## Crear los perfiles desde una terminal

1. Abra la terminal en la carpeta que contiene `manage.py` y active el entorno virtual que usa para UBALAC. Use las variables de conexión del ambiente donde quiere crear los grupos. Este comando viene incluido en `apps/accounts/management/commands/crear_perfiles.py`.
2. Si el ambiente aún no tiene las migraciones de la versión de permisos por módulo, ejecute `python manage.py migrate --noinput`. Esta actualización no agrega migraciones.
3. Revise qué grupos se crearían: `python manage.py crear_perfiles --simular`.
4. Ejecute `python manage.py crear_perfiles`.
5. En **Django Admin → Grupos**, revise los grupos de UBALAC y sus permisos. En **Usuarios**, seleccione el **rol operativo** correspondiente y asigne el grupo a las personas que lo necesiten. Mantenga el rol actual de las cuentas de conductores y recolectores.

| Grupo | Acceso inicial |
| --- | --- |
| UBALAC · Administrador | Administración operativa y gestión de los módulos autorizados al rol. No otorga acceso como superusuario de Django. |
| UBALAC · Supervisor | Gestiona programación, recorridos, recibidos y novedades según el rol actual. |
| UBALAC · Laboratorio | Valida báscula y consulta la programación y los módulos habilitados al rol. |
| UBALAC · Contabilidad | Consulta recibidos, liquidaciones, informes y los módulos que ya tiene el rol. |
| UBALAC · SST / Recursos Humanos | Solo consulta de inspecciones de inicio y encuestas de fatiga al cierre. |
| UBALAC · Inspecciones | Solo consulta de inspecciones, para quien no necesita ver fatiga. |
| UBALAC · Consulta | Consulta los módulos disponibles para este rol. |
| UBALAC · Conductor | Grupo organizativo; conserva los permisos del rol operativo Conductor. |
| UBALAC · Recolector | Grupo organizativo; conserva los permisos del rol operativo Recolector. |

El comando solo crea grupos faltantes: conserva los grupos existentes, sus reglas y las cuentas. Los grupos de Conductor y Recolector se dejan sin reglas explícitas para que añadir el grupo con su rol correspondiente no cambie el acceso de la app. Para esos usuarios, no active **Usar solo permisos por módulos** si quiere conservar la configuración actual.

Para ajustar un grupo administrativo, edite sus reglas en Django Admin. Puede elegir **Oculto**, **Solo consulta** o **Consulta y edición**. Si asigna varios grupos, se aplica el nivel más amplio; una regla individual puede limitar o ampliar ese nivel. Desde **Django Admin → Usuarios → Descargar permisos Excel** puede comprobar el acceso efectivo.
