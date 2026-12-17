# Bokiy: servidor de prueba

Servidor de **prueba** con dinero simulado. No mueve plata real.

Usuario de demo: teléfono `+59170000000`, PIN `1983`.

## Archivos

- `main.py`: el servidor (API).
- `requirements.txt`: lista de librerías que necesita.
- `index.html`: la app de Bokiy (por ahora la versión de prueba, todavía sin conexión al servidor).
- `README.md`: este archivo.

## Cómo ponerlo en internet

**1. Subir los archivos a GitHub**

1. En github.com toca **New repository**, ponle de nombre `bokiy-server` y créalo.
2. En la página del repositorio elige **uploading an existing file**.
3. Arrastra los 4 archivos y toca **Commit changes**.

**2. Publicarlo en Render**

1. Entra a render.com y regístrate con tu cuenta de GitHub.
2. Toca **New +**, luego **Web Service**, y elige el repositorio `bokiy-server`.
3. Completa así:
   - **Runtime / Language:** Python 3
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `uvicorn main:app --host 0.0.0.0 --port $PORT`
   - **Instance type:** Free
4. Toca **Create Web Service** y espera a que diga **Live**.

## Cómo probarlo

Con la dirección que te da Render (algo como `https://bokiy-server.onrender.com`):

- `/` muestra la app de Bokiy.
- `/health` debe responder `{"ok":true}`.
- `/docs` es una página para probar cada función de la API con botones.

Para probar en `/docs`: abre **POST /auth/login**, toca **Try it out**, escribe
`{"phone": "+59170000000", "pin": "1983"}` y copia el `token` que devuelve. Arriba a la derecha toca **Authorize**, pega el token y ya puedes probar las demás.

## Cosas que debes saber (plan gratis de Render)

- Si nadie lo usa por un rato, el servidor se duerme y la primera visita tarda cerca de un minuto.
- Los datos viven en un archivo temporal: se reinician cuando el servidor se reinicia o se actualiza. Siempre vuelve el usuario de demo con sus 4 cuentas.

## Seguridad que ya incluye

- El PIN se guarda cifrado (bcrypt), nunca en texto.
- Después de 5 PIN incorrectos, la cuenta se bloquea 15 minutos.
- Las sesiones vencen a las 12 horas.
- Cada usuario solo ve y usa sus propias cuentas.
- El dinero se guarda en centavos, para evitar errores de decimales.

## Antes de usarlo con dinero real

Este servidor es la base, pero no alcanza todavía. Falta:

- Cambiar a una base de datos permanente (PostgreSQL): poner su dirección en la variable `DATABASE_URL` y agregar `psycopg2-binary` a `requirements.txt`.
- Desactivar la página `/docs` y limitar los intentos por dirección IP.
- Registro de usuarios con verificación de celular.
- Una revisión de seguridad hecha por un especialista en pagos.
- Los convenios con los bancos y los permisos legales que correspondan.
