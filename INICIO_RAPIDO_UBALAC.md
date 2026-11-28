# Actualización UBALAC 1.4

Los dos proyectos se integraron sobre los ZIP reenviados. Primero actualice la web en Railway; luego pruebe e instale el móvil. Para los detalles de cada cambio y los casos de prueba vea `UBALAC_ACTUALIZACION_1_4.md`.

## 1. Web y API en Railway

1. Respalde PostgreSQL. Descomprima el ZIP web y copie **el contenido de la carpeta interna** a la raíz del repositorio desplegado, junto al `manage.py` y `railway.json`. Conserve su repositorio y las variables de Railway.
2. Verifique que el servicio web use su `DATABASE_URL` de PostgreSQL y las variables de producción existentes. Para el correo, use `.env.railway.example` o `.env.railway.smtp.example` como referencia. Si usa Gmail por SMTP, la contraseña de aplicación se carga solo en Railway como `DJANGO_EMAIL_HOST_PASSWORD`. No sobrescriba otras variables con los valores de ejemplo.
3. Publique los cambios en la rama que despliega Railway. El paso previo valida la configuración de notificaciones y, si es válida, ejecuta `python manage.py migrate --noinput`. Revisar `/api/v1/health/` después del despliegue; luego comprobar inicio de sesión y un turno de prueba. El endpoint de salud solo comprueba la conexión con la base.

## 2. Móvil con Expo: prueba en tiempo real

Desde la carpeta interna del ZIP móvil, donde está `package.json`, en Windows PowerShell:

```powershell
npm ci
$env:EXPO_PUBLIC_API_URL = "https://registro-lacteo-ubalac-production.up.railway.app"
```

Si Railway usa otro dominio, ajuste la URL. Use la raíz HTTPS, sin `/api/v1/` ni la ruta de inicio de sesión.

El comando de **Expo Go** es `npx expo start --go --clear`. Esta app requiere SQLCipher y un módulo Bluetooth propio, que no están disponibles en Expo Go. El QR puede aparecer, pero la app completa requiere **UBALAC como cliente de desarrollo**. No cambie el cifrado ni borre la base local para forzar la prueba.

Con Android Studio, SDK y el teléfono con depuración USB (o un emulador), compile e instale una vez:

```powershell
npx expo run:android --device
```

Para las siguientes sesiones, con el cliente instalado y computador y teléfono en la misma Wi-Fi, ejecute:

```powershell
npx expo start --dev-client --clear
```

Abra el enlace/QR en **UBALAC de desarrollo**, no en Expo Go. Si la red impide conectarse por LAN, use `npx expo start --dev-client --tunnel`. No use `expo prebuild --clean` en Android: el ZIP ya trae el proyecto nativo con el módulo de impresora. Si el celular es de operación, use un dispositivo de pruebas o conserve la firma instalada y sus datos pendientes.

## 3. APK para uso sin Metro

Desde la raíz del móvil después de `npm ci`:

```powershell
cd android
.\gradlew.bat assembleRelease
```

Salida: `android/app/build/outputs/apk/release/app-release.apk`. Para actualizar una instalación, use la firma con que se instaló y un código de versión superior al ya publicado. El Gradle incluido conserva el perfil de firma de prueba de los proyectos originales. Como alternativa, con una cuenta EAS vinculada al proyecto: `npx eas-cli@latest build --platform android --profile preview`.

## 4. Validación del piloto

Sincronice datos pendientes antes de incorporar a los conductores al nuevo flujo. En un teléfono de prueba, valide AM/PM, cambio de placa con/sin kilometraje, solicitud de productor, varios productos de suero y una impresión real de 58 mm. Actualice el móvil antes de habilitar multirruta en operación.

Referencias: [Expo CLI](https://docs.expo.dev/more/expo-cli/), [SQLCipher en Expo](https://docs.expo.dev/versions/v57.0.0/sdk/sqlite/#sqlcipher), [Railway: pre-deploy](https://docs.railway.com/deployments/pre-deploy-command).
