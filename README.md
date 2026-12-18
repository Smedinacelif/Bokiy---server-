# Bokiy: servidor de prueba (con registro y base de datos)

Servidor de **prueba** con dinero simulado. No mueve plata real.

Cuenta de demo: celular `70000000`, PIN `1983`.
Código de verificación de prueba (no se envía ningún SMS): `123456`.

## Archivos

- `main.py`: el servidor (API).
- `requirements.txt`: librerías que necesita.
- `index.html`: la app de Bokiy. Cuando la sirve este servidor, se conecta sola a él.
- `README.md`: este archivo.

## Paso 1: actualizar GitHub

1. Entra a tu repositorio `bokiy-server` en GitHub.
2. Toca **Add file**, luego **Upload files**.
3. Arrastra los 4 archivos (reemplazan a los anteriores) y toca **Commit changes**.

Render empieza a desplegar solo. Todavía no guarda datos de forma permanente: falta el paso 2.

## Paso 2: crear la base de datos permanente (Neon, gratis)

1. Entra a neon.tech y regístrate (puedes usar tu cuenta de GitHub).
2. Toca **Create project**. Nombre: `bokiy`. Si puedes elegir región, elige la de São Paulo, que es la más cercana a Bolivia.
3. En el panel del proyecto toca **Connect** y copia la **connection string**. Empieza con `postgresql://`.
4. En Render abre tu servicio, ve a **Environment** y toca **Add Environment Variable**.
   - **Key:** `DATABASE_URL`
   - **Value:** pega la connection string.
5. Toca **Save, rebuild, and deploy** y espera a que diga **Live**.

Importante: la connection string es como una contraseña. No la pegues en GitHub, en chats ni en capturas.

## Cómo probarlo

1. Abre tu link de Render. Primero verás el inicio de sesión.
2. Toca **Regístrate** y crea tu cuenta con tus datos reales.
3. Inicia sesión con tu celular y tu PIN.
4. Vincula una cuenta de banco y haz un pago de prueba.
5. Para comprobar que los datos son permanentes: en Render toca **Manual Deploy**, **Restart service**. Cuando vuelva, inicia sesión otra vez. Tus datos deben seguir ahí.

## Variables opcionales (Render, Environment)

| Variable | Para qué sirve |
|---|---|
| `DATABASE_URL` | Dirección de la base de datos (Neon). Sin ella los datos se borran al reiniciar. |
| `SEED_DEMO` | Pon `0` para quitar la cuenta de demo (celular 70000000). |
| `VERIFY_CODE` | Cambia el código de verificación de prueba. |
| `RATE_LIMIT` | Pedidos de acceso por minuto y por IP. Por defecto 40. |
| `DISABLE_DOCS` | Pon `1` para apagar la página `/docs`. |

## Qué guarda y qué protege

- Guarda nombre, correo, dirección y celular de quienes se registren. Son datos personales reales: úsalo solo con gente de confianza mientras sea una prueba.
- El PIN se guarda cifrado (bcrypt), nunca en texto.
- Después de 5 PIN incorrectos, la cuenta se bloquea 15 minutos.
- Hay límite de intentos por dirección IP en el registro y el inicio de sesión.
- Las sesiones vencen a las 12 horas. Cerrar sesión las cancela en el servidor.
- Cada usuario solo ve y usa sus propias cuentas y pagos.
- El dinero se guarda en centavos, para evitar errores de decimales.
- Los PIN obvios (0000, 1234, 4321...) se rechazan.

## Antes de usarlo con dinero real

Este servidor es la base, pero todavía falta:

- SMS real para verificar el celular (hoy el código es fijo).
- Verificar identidad (carnet y selfie).
- Textos legales: términos y condiciones y política de privacidad.
- Una revisión de seguridad hecha por un especialista en pagos.
- Los convenios con los bancos y los permisos de ASFI.
