# API v1 para aplicación móvil

Base: `/api/v1/`. Excepto `health/` y `auth/token/`, todas las rutas requieren token.

## Autenticación

```http
POST /api/v1/auth/token/
Content-Type: application/json

{"username":"recolector1","password":"..."}
```

```http
Authorization: Token <token>
```

La respuesta incluye `expires_at`, usuario y rol. El token vence a las 12 horas por defecto y un nuevo inicio de sesión revoca el anterior.
Si el administrador configuró un ID de equipo para el conductor, incluya `X-Device-ID: <id>` en el inicio de sesión y en todas las peticiones con token; un ID distinto o ausente será rechazado. La app genera y comunica este ID al administrador para registrarlo desde **Conductores** en la plataforma.

`GET /api/v1/drivers/me/configuration/` devuelve la fecha operativa de Colombia, los permisos, las programaciones vigentes del conductor, el plan en ejecución si existe y los catálogos operativos del día. No entrega contraseñas ni permite cambiar asignaciones desde el teléfono.

## Catálogos

- `GET /api/v1/producers/`
- `GET /api/v1/producers/collection/?trip=<uuid>&search=<texto>` (selector para registrar recolecciones)
- `GET /api/v1/vehicles/`
- `GET /api/v1/routes/`
- `GET /api/v1/route-trips/` (recorridos propios para conductor y recolector; todos para administración)

Los objetos de productor conservan las claves anteriores `assigned_driver`, `assigned_route`, `assigned_routes` y `assigned_vehicle` para compatibilidad con la aplicación móvil. En la configuración del conductor y el selector de recolecciones, las rutas reflejan la programación/recorrido vigente; fuera de ese contexto, las asignaciones antiguas que ya no pertenecen a la ficha del productor se devuelven vacías (`null` y `[]`).

Para conductores y recolectores, los catálogos operativos se filtran por el plan del día y el recorrido en curso. Las fechas futuras se consultan en Programaciones; no habilitan el inicio hoy. Sin un plan operativo, los catálogos del día quedan vacíos.

El selector de recolecciones devuelve todos los productores activos para un recorrido del usuario autenticado. Devuelve antes los que tienen `assigned_to_trip: true`, y marca los demás con `requires_review: true`. La respuesta paginada usa `count`, `next`, `previous` y `results`. Conserve el orden del servidor y siga `next` para consultar más resultados. `search` permite buscar por nombre, finca, municipio o vereda. Para recorridos antiguos sin programación, el catálogo se limita a los productores incluidos explícitamente en el perfil del conductor si existe esa selección; en caso contrario, incluye los productores activos.

Para abrir un recorrido, publique el turno con la placa vinculada a su ruta y conductor y registre la inspección apta de la placa. Use `POST /api/v1/route-trips/` con `{"schedule":"<uuid-plan>","route":"<uuid>","vehicle":"<uuid>","product":"<uuid>","inspection":"<uuid>"}`. El servidor verifica fecha, relaciones y disponibilidad. Los recibidos del recorrido se limitan a sus productores y producto. Cierre mediante `POST /api/v1/route-trips/<uuid>/close/` después de sincronizar la encuesta de fatiga.

## Registrar recolección

El teléfono crea `external_id` antes del primer intento y lo conserva durante cada reenvío.

```http
POST /api/v1/receipts/
Content-Type: application/json
Authorization: Token <token>

{
  "external_id": "7b101570-3b6e-4b2c-a4f1-53eefdf816ea",
  "producer": "0d0f0c60-f22c-4dd0-9bbb-edc8402f47c4",
  "vehicle": "e2bba9af-3182-4796-9045-8e455aa22182",
  "collected_at": "2026-09-24T13:30:00-05:00",
  "liters": "125.50",
  "observations": "Ruta norte"
}
```

- Primera creación: HTTP `201`.
- Reintento del mismo UUID por el mismo usuario: HTTP `200` y el registro existente. Si otro usuario lo registró, HTTP `409`.
- Roles de escritura: administrador, supervisor, recolector y conductor.
- El servidor define origen, estado, usuario y consecutivo.

### Recolección fuera de programación

Si el productor tiene `requires_review: true`, use `POST /api/v1/producer-requests/collection/` con `external_id`, `producer`, `trip`, `product`, `collected_at` y `liters`. Todos los identificadores son UUID. Envíe el producto del recorrido y la fecha original con zona horaria. Los campos `observations`, `support_type`, `payment_method` y `support_number` son opcionales. El servidor toma la ruta y la placa del recorrido.

- `201` devuelve una solicitud `kind: OUTSIDE_ROUTE`, con `review_status: PENDING` y la captura en `collection`. Muestre «Pendiente de aprobación» y conserve el `id` de la solicitud. `collection.receipt` será `null` mientras no exista un recibido confirmado.
- `200` devuelve la solicitud existente al reenviar el mismo `external_id` con la misma captura. `409` con `code: EXTERNAL_ID_CONFLICT` indica que el identificador corresponde a otros datos. `409` con `code: PRODUCER_ASSIGNED` indica que el productor ya está en el recorrido y se debe actualizar el catálogo.
- Consulte el estado con `GET /api/v1/producer-requests/<id>/` o `GET /api/v1/producer-requests/?kind=OUTSIDE_ROUTE`. Sin `kind`, el listado devuelve las solicitudes de alta. Los estados son `PENDING`, `NEEDS_INFO`, `APPROVED` y `REJECTED`.
- La aprobación en **Solicitudes de productores** crea el recibido del conductor original. Con `APPROVED`, use `collection.receipt` en `GET /api/v1/receipts/<uuid>/voucher/`. Reserve la impresión del comprobante oficial para ese momento.
- Para un productor que todavía no existe en el maestro, sigue disponible `POST /api/v1/producer-requests/` para solicitar el alta del productor.

## Datos del comprobante

```http
GET /api/v1/receipts/<uuid>/voucher/
Authorization: Token <token>
```

La respuesta contiene `document_type`, `copy_for` y todos los datos necesarios para una tirilla de 58/80 mm: número, fecha, productor, documento, finca, vehículo, recolector, litros, observaciones, estado y código UUID.

La app debe imprimir los datos devueltos por el servidor y no inventar consecutivos. Un comprobante con estado `VOIDED` debe mostrar claramente “ANULADO”.

## Reglas del cliente móvil

- Guardar token y cola local en almacenamiento cifrado.
- Mantener el mismo `external_id` en todos los reintentos.
- Considerar éxito tanto `200` como `201`.
- No reintentar automáticamente errores `400` o `403`.
- Usar espera exponencial para errores temporales.
- Borrar token y datos sensibles al retirar el dispositivo.
- Para impresión Bluetooth, formatear la respuesta a 58 u 80 mm sin alterar litros ni consecutivo.
