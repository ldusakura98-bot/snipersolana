# Librito de viaje con QRs (Pasto → Máncora)

Cada parada tiene un QR. Al escanearlo se abre `pagina.html#parada-N&k=…`. Si ella responde
bien a la pregunta, el navegador descifra la frase semilla de una wallet con USDT y tu mensaje.

## Cómo está protegido

- La frase semilla **solo existe en memoria** mientras corre el script: no se imprime, no se escribe
  en disco y no está en el repo. La página solo lleva el texto cifrado.
- Llave = **Argon2id**(`respuesta normalizada` + `llave del QR`, salt aleatorio de 16 bytes por parada),
  con 128 MiB, 3 pasadas y 1 hilo. Cifrado **AES-256-GCM**, con nonce aleatorio y el id de la parada
  como dato autenticado (AAD).
- **La llave del QR** (128 bits aleatorios) va después del `#` de la URL, y el navegador nunca la envía
  a ningún servidor. Así, la página publicada **no se puede atacar a fuerza bruta** por sí sola: hace falta
  el librito físico *y* la respuesta. Por eso los QR son secretos: no los publiques ni les saques foto en redes.
- La página no tiene backend, no carga nada de fuera y su CSP bloquea cualquier conexión de red.
  Si la respuesta falla, solo dice «No es esa».
- Normalización (igual en Python y en el navegador): minúsculas, sin tildes ni diéresis (ñ→n), sin espacios.
- La parada se cifra y luego se descifra otra vez para comprobarla antes de guardarla. El script
  **nunca sobrescribe** una parada que ya existe, porque podría tener fondos.

Archivos que se generan en `salida\` (ignorados por git):

| Archivo | ¿Publicar? | Contenido |
|---|---|---|
| `publicar\pagina.html`, `publicar\index.html` | **Sí** | Página con datos cifrados (sin direcciones) |
| `paradas.json` | No (no hace daño) | Export: id, pregunta, salt, nonce, ciphertext, kdf, dirección |
| `PRIVADO_llaves_qr.csv` | **Nunca** | Llave de cada QR y direcciones. Guárdalo en una USB: sirve para reimprimir un QR |
| `qr\parada-N.png`, `qr\imprimir.html` | **Nunca** | Los QR para imprimir |

> Si ella pierde el librito: con `PRIVADO_llaves_qr.csv` y la respuesta puedes reimprimir el QR
> (`construir`). Sin el CSV y sin el librito, esos fondos se pierden. Ni tú ni nadie podrá recuperarlos.

## Plan: 6 paradas × $50 en USDT‑TRC20, con ~$3 de TRX por wallet

Costo de un envío de USDT‑TRC20 sin energía propia, a 100 sun por unidad de energía (dic. 2026,
TRX ≈ $0,278):

| Destino del envío | TRX quemados | ¿Alcanza con $3 (~10,8 TRX)? |
|---|---|---|
| Dirección que **ya tiene** USDT | ~6,5 TRX | **Sí**, para un solo envío |
| Dirección que **nunca tuvo** USDT | ~13,4 TRX | **No** |

Plan:
- **Tulcán (parada‑1): ~$4,50 de TRX (~16 TRX).** El primer envío probablemente va a una billetera
  suya sin USDT, y esa parada paga los ~13,4 TRX.
- **Las demás paradas: $3 de TRX (~10,8 TRX).** Desde ahí ella manda todo de una vez a esa billetera
  principal, que ya tiene USDT, o a un depósito TRC20 de exchange que ya haya usado: ~6,5 TRX.
- El TRX que mandas también **activa** la cuenta TRON. Por eso **manda primero el TRX y después el USDT**.
- La página le explica esto a ella al abrir cada parada.
- Antes de confirmar, TronLink muestra la comisión estimada. Si no alcanza, se puede mandar un poco
  más de TRX a esa dirección.
- Si el TRX sube o baja mucho antes del viaje, recalcula: 6,5 o 13,4 TRX × precio.

(`--red solana` sigue disponible: 0,01 SOL por wallet, comisiones de centavos.)

### Dos sobres por parada

Cada QR abre dos sobres, cada uno con su propia pregunta y su propio cifrado:

- **💰 `dinero`**: la clave de la wallet. Normalmente es una pregunta tipo Kahoot (`"opciones"`, de 2 a 4 botones
  de colores). Ella lo abre el día que recibe el librito y mueve los USDT a su billetera ese mismo día.
- **✉️ `viaje`**: tu mensaje, para abrirlo al llegar a cada ciudad. No contiene dinero.

Con 4 opciones cualquiera puede acertar probando, así que lo que protege el dinero es **el librito físico**
(la llave del QR). Por eso conviene que mueva los USDT a su billetera el mismo día.
Al generar, el script pregunta el **número** de la opción correcta y no lo guarda.

### Formato: 12 palabras o clave privada

- `--formato frase` (por defecto): 12 palabras, compatibles con Phantom y TronLink.
- `--formato clave` (solo TRON): clave privada de 64 caracteres. En la página, ella toca **Copiar clave**
  y la pega en TronLink, en *Importar billetera → Clave privada*. Buscar prefijos es **~100 veces más rápido**:
  `TQmAL` tarda 1–2 min y `TQMALm` unos 20–60 min.

### Prefijo personalizado (acrónimo) por parada

En `mis_paradas.json` cada parada puede tener `"prefijo"`, por ejemplo `"TQmAL"`. El script prueba
frases nuevas hasta que la dirección empiece así. Usa todos los núcleos y muestra el avance.
La frase sigue siendo aleatoria; solo se descartan las que no encajan.

- En TRON toda dirección empieza por **T** y el 2º carácter es **siempre mayúscula** (A–Y, sin I ni O).
- No existen `0`, `O`, `I` ni `l` (L minúscula). Si pones un prefijo imposible, el script avisa antes de empezar.
- Tiempo medio aproximado en un PC de 8 núcleos: `TQ` al instante · `TQm` segundos · `TQmA` ~1 min ·
  `TQmAL` ~20–60 min · **`TQMALm` (6 letras) ~12–24 h**. Si toca mala suerte, puede tardar 2–3× más.
- Para una parada concreta, `"sin_mayusculas": true` en `mis_paradas.json` acepta mayúscula o minúscula
  desde el 3er carácter. Con 6 letras baja a ~1 h, pero puede salir `TQmaLM` en vez de `TQMALm`.
- **`"sufijo"`** hace que la dirección **termine** así (p. ej. `"bic"`). Sus letras suman al prefijo:
  `T…bic` ~1 min · `TQ…bic` ~20 min · `TQm…bic` ~18 h. Combinaciones más largas (como `TQMALm…bic`)
  tardarían años, y el script las rechaza antes de empezar.
- Las de 6 letras genéralas **solas, de noche**: `python librito.py generar --solo parada-7`.
  Con `--sin-mayusculas` (desde el 3er carácter, `TQmal` = `TQMAL`) es ~8× más rápido con 5 letras.
- Deja el PC enchufado. Con Ctrl+C cancelas; la parada en curso no se guarda.
- En la página, el prefijo aparece resaltado en la dirección.

Contratos oficiales de USDT. Compruébalos al enviar:
Solana `Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB`, TRON `TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t`.

---

## Paso a paso en Windows

### 1. Preparar (una vez)

1. Instala **Python 3.13** desde python.org y marca «Add python.exe to PATH».
2. Descarga esta carpeta `librito-viaje` en, por ejemplo, `C:\librito-viaje`. Puedes usar el ZIP de la
   rama en GitHub o `git clone`.
3. Abre **PowerShell** y ejecuta:

```powershell
cd C:\librito-viaje
py -3.13 -m venv .venv
Set-ExecutionPolicy -Scope Process Bypass
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy mis_paradas.ejemplo.json mis_paradas.json
notepad mis_paradas.json
```

En el Bloc de notas escribe tus **preguntas** y **mensajes**. Las respuestas **no** van ahí.
Elige respuestas que nadie pueda sacar de sus redes sociales.

En cada sesión nueva de PowerShell repite `cd C:\librito-viaje`, `Set-ExecutionPolicy -Scope Process Bypass`
y `.\.venv\Scripts\Activate.ps1`.

### 2. Parada de prueba (con $1)

```powershell
# Recomendado: desconecta el WiFi mientras generas
python librito.py generar --solo parada-0
```

El script te pide la respuesta dos veces, sin mostrarla. Al final imprime la **dirección** para fondear.

Publica la página (paso 3) y luego crea el QR con la URL definitiva:

```powershell
python librito.py construir --url https://TU-SITIO.netlify.app/pagina.html
start salida\qr\parada-0.png
```

Prueba completa:
1. Desde tu exchange o wallet envía primero **$3 de TRX** y luego **1 USDT (TRC20)** a esa dirección.
2. Escanea el QR desde la pantalla con **su tipo de teléfono**, si puedes con el suyo. Primero pon una
   respuesta incorrecta y comprueba que solo dice «No es esa». Luego pon la buena, con mayúsculas o tildes distintas.
3. Toca «Mostrar las 12 palabras» e impórtalas en TronLink. Comprueba que la dirección
   coincide y que ves el 1 USDT.
4. **Manda ese 1 USDT a una dirección que ya tenga USDT.** Antes de confirmar, mira la comisión que muestra TronLink. Así compruebas que los $3 alcanzan.
5. Si el teléfono se quedó colgado en «Pensando…» (pasa en móviles muy viejos), genera las paradas
   reales con `--memoria-mib 64`.

### 3. Publicar la página

**Opción A: Netlify Drop (la más fácil)**
1. Entra en https://app.netlify.com/drop con tu cuenta. Si no inicias sesión, el sitio se borra.
2. Arrastra la carpeta `C:\librito-viaje\salida\publicar`.
3. En *Project configuration → Change project name* elige un nombre. La URL queda así:
   `https://ese-nombre.netlify.app/pagina.html`.
4. Cada vez que regeneres, ve a *Deploys* y vuelve a arrastrar la carpeta `publicar`.

**Opción B: GitHub Pages**
1. Crea un repositorio **nuevo** y público, por ejemplo `librito`. No uses este.
2. Sube **solo** `pagina.html` e `index.html` de `salida\publicar` con *Add file → Upload files*.
3. Ve a *Settings → Pages → Deploy from a branch → main / (root)*.
4. La URL queda así: `https://TU-USUARIO.github.io/librito/pagina.html`.

### 4. Todas las paradas

```powershell
python librito.py generar
```

Las paradas que ya existen (como `parada-0`) se omiten. Te pregunta una por una, de Tulcán a Cuenca.
Después:

```powershell
python librito.py construir
```

Reutiliza la URL guardada. Vuelve a subir `salida\publicar` (paso 3). Abre `salida\qr\imprimir.html`
y pulsa Ctrl+P: sale una hoja por parada para el librito.

Antes de imprimir, abre en el teléfono cada QR desde la pantalla. Comprueba que carga su ciudad.
No hace falta responder.

### 5. Fondear

`salida\PRIVADO_llaves_qr.csv` (o la consola) tiene la dirección de cada parada. A cada una envíale los
**primero el TRX** (~$4,50 a Tulcán y $3 al resto) y **después los USDT‑TRC20**. Comprueba en TronScan que llegaron.

Al terminar: guarda `PRIVADO_llaves_qr.csv` en una USB y bórralo del PC. Borra también `salida\qr`
cuando ya hayas impreso.

## Notas

- `vendor/hash-wasm-argon2-4.13.0.umd.min.js` es [hash-wasm](https://github.com/Daninet/hash-wasm) 4.13.0 (MIT),
  copiado sin cambios de npm. SHA‑256: `acfe11b015852f593aaddc51116f71dc7850e4551e6b34d42c1f88cf39635f03`.
- Rutas de derivación: Solana `m/44'/501'/0'/0'` (Phantom), TRON `m/44'/195'/0'/0/0` (TronLink).
  Se comprobaron con el vector conocido «abandon … about».
- Para probar la página en el PC usa `cd salida\publicar` y `python -m http.server 8000`. Luego abre la URL
  del QR cambiando el dominio por `http://localhost:8000`. Con `file://` no funciona igual en todos los navegadores.
