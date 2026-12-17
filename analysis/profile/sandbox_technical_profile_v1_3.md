# Perfil técnico del sandbox v1.3 · APROBADO por el owner (13/12/2026; P2.1 y P2.2 corregidos el 14/12/2026; P3.5 ampliado el 16/12/2026; P3.4 y P3.9 el 17/12/2026)

**Estado:** aprobado completo por el owner el 13/12/2026.
- P1.14 se resolvió como en el B2B.
- Los bloques P1, P2 y P3 se aprobaron tal cual.
- Este texto reemplaza al borrador `perfil-tecnico-sandbox-v1-borrador-20261213.md`.

**Qué es.** Las decisiones técnicas que valen para **toda** ficha del sandbox, para que nadie las improvise pedido a pedido: ni el armador de la ficha, ni GPT, ni el examinador.
- Es el "perfil técnico del proyecto" de la precedencia del catálogo: está por encima de los valores por defecto de los STD y por debajo de la ficha.
- La decisión D15 dice que, sin perfil vigente, la respuesta es `REQUIRES_DECISION`.

**De dónde sale cada punto:**
- **B2B:** precedente del contrato `contracts/sbx-b2b-login.openapi.yaml` y del código del login B2B, que ya funcionan;
- **STD:** los estándares del repo;
- **REV:** la revisión del 13/12 de la ficha del login de Saly;
- **OWNER:** decisión del owner.

**Regla general:**
- La ficha decide lo de negocio.
- El perfil decide cómo se escribe y cómo se implementa.
- Lo que no decide ninguno de los dos, nadie lo inventa: es `REQUIRES_DECISION`.

## P1. Contratos (OpenAPI)

| # | Decisión | Origen |
|---|---|---|
| P1.1 | OpenAPI 3.0.3, en `contracts/<slug>.openapi.yaml`, con `operationId` en camelCase y `x-requirement-ids` en cada operación | B2B |
| P1.2 | Rutas: las de la ficha. Solo si la ficha no las define se usa `/api/v1/…` | Precedencia y STD-API-01 |
| P1.3 | **Petición:** son `required` exactamente los campos de `schema_required` o `query_required` de la ficha. Formatos, longitudes y `additionalProperties` solo se declaran si la ficha los define; si no, no se declaran y no se examinan | REV y ficha |
| P1.4 | **Petición inválida:** se responde con lo que diga `invalid_request_handling` de la ficha. No se declaran 400 ni 422 salvo que la ficha los defina | REV |
| P1.5 | **Respuesta:** todos los campos que la ficha lista en un cuerpo son `required`, y el cuerpo es cerrado (`additionalProperties: false`) | B2B |
| P1.6 | **Varias formas para un mismo código HTTP** (por ejemplo AUTHENTICATED y MFA_REQUIRED en 200): un `oneOf` con un esquema cerrado por forma y `outcome` fijo en cada una. Un campo marcado `DENY` no aparece en esa forma | REV y B2B |
| P1.7 | **Tipos:** un token, identificador o código es `string` sin formato ni longitud, salvo que la ficha defina su formato **de contrato**. Lo que la ficha dice de cómo se *genera* es del backend, no del esquema | B2B (`token: string`) |
| P1.8 | Fecha y hora: `string`, `format: date-time`, en UTC | REV |
| P1.9 | **Errores:** el cuerpo de la ficha en `application/json`. ProblemDetail solo si la ficha no define cuerpo de error. Cada respuesta de error lleva `x-error-codes: [<código>]` | Precedencia, B2B y STD-API-04 |
| P1.10 | `trace_code`: patrón `^SBX-[0-9]{8}-[A-Z0-9]{8}$` (SBX-AAAAMMDD-XXXXXXXX) | B2B |
| P1.11 | 429: encabezado `Retry-After` obligatorio, entero ≥ 0, en segundos | STD-API-05 y B2B |
| P1.12 | **Seguridad:** el esquema `bearerAuth` (`http`, `bearer`). Las operaciones protegidas declaran **solo** `bearerAuth`; las públicas, `security: []`. Si una operación protegida responde igual sin token, se dice en la descripción, **nunca** con una alternativa anónima `{}` | B2B |
| P1.13 | Un contrato declara **solo** las operaciones de su ficha. Las que la ficha nombra como de otra pantalla (`consumers`) no se declaran | REV |
| P1.14 | **Encabezados de rastreo:** v1 **no exige ni examina** `X-Request-Id` ni `X-Correlation-Id`. El `correlation_id` va en el cuerpo de las respuestas que la ficha indique, como en el B2B. Es una excepción documentada a esa parte de STD-API-05; el resto de STD-API-05 (por ejemplo `Retry-After`, P1.11) sigue vigente | OWNER (13/12/2026), por precedente B2B |

## P2. Backend (Spring, `apps/time-service`)

| # | Decisión | Origen |
|---|---|---|
| P2.1 | **Parámetros** (tiempos, umbrales, límites): se leen con `@Value("${app.<producto>.<área>.<parámetro>:<valor de la ficha>}")`, con la clave de la propiedad y el valor de la ficha como respaldo, como en el precedente B2B. No hay otros números escritos en la lógica. No se exige el archivo de propiedades de Spring: solo se modifica si el lote lo tiene como escribible. Las pruebas fijan los valores con `@SpringBootTest(properties=…)` | B2B (corregido el 14/12/2026, decisión del owner) |
| P2.2 | **Cuentas de prueba:** la migración las siembra con un hash de arranque. Al iniciar, el servicio reemplaza el hash de las cuentas ficticias que aún lo tienen por el valor de `app.<producto>.auth.default-password-bcrypt`, que se lee con `@Value("${app.<producto>.auth.default-password-bcrypt:}")`. Si está vacía, el servicio no reemplaza ningún hash. Las pruebas fijan esa propiedad con un bcrypt conocido | B2B y REV; respaldo vacío por decisión del owner del 14/12/2026 |
| P2.3 | **Correo:** se recortan los espacios y se pasa a minúsculas. La contraseña nunca se recorta ni se normaliza | B2B |
| P2.4 | **Tiempo uniforme:** siempre se verifica con bcrypt, contra un hash ficticio si la cuenta no existe. El tiempo no se mide en las pruebas | B2B |
| P2.5 | **Bloqueo:** se cuenta desde los intentos guardados dentro de la ventana. Estando bloqueado se responde 429 sin verificar la contraseña. **Los valores los define la ficha;** si faltan, `REQUIRES_DECISION` | B2B |
| P2.6 | **Token de sesión:** 32 bytes aleatorios en base64url sin relleno. Se guarda solo su SHA-256 en hexadecimal | REV |
| P2.7 | **Vencimiento de la sesión:** `expires_at` = creación + duración absoluta. Se rechaza por inactividad si pasa más que la inactividad desde `last_seen_at`. Cada llamada protegida válida actualiza `last_seen_at`. No hay renovación salvo que la ficha la defina. Al detectar el vencimiento se marca `EXPIRED` | REV |
| P2.8 | `correlation_id`: lo genera el servidor en cada petición (UUID). Va en el cuerpo de las respuestas que la ficha indique y en los logs (ver P1.14) | STD D9 |
| P2.9 | `trace_code`: uno por cada error ocurrido, con el formato de P1.10, en el log junto con el `correlation_id` | B2B y STD D2 |
| P2.10 | **Auditoría:** una línea de log estructurada por evento de seguridad, con `correlation_id`. Solo se usa una tabla si la ficha la define | REV |
| P2.11 | **503:** si la base de datos no está disponible. Cualquier otra excepción no controlada da 500 | REV |
| P2.12 | **Proveedores externos** (CAPTCHA, correo, SMS, IdP): no se implementan en el sandbox. Sus reglas quedan fuera de alcance y no se examinan, salvo que la ficha defina un simulador | REV |

## P3. Frontend (Next.js, `frontend/`)

| # | Decisión | Origen |
|---|---|---|
| P3.1 | **Token:** en `sessionStorage`, con la clave que diga la ficha. Se envía como `Authorization: Bearer` | Ficha y B2B |
| P3.2 | **Volver a la ruta pedida:** `?next=<ruta interna del producto>`. Si no es interna, se ignora y se va a la ruta por defecto | B2B |
| P3.3 | Un usuario con sesión válida que entra al login va a la ruta por defecto | REV |
| P3.4 | Una ruta de destino que aún no existe muestra una página "Vista de referencia". Con sesión válida, su enlace es "Ir a Inicio", a la ruta por defecto; sin sesión, es "Volver al inicio de sesión", a la ruta del login del producto. Nunca enlaza a la misma página | REV y Saly L20; enlaces según la sesión: OWNER (17/12/2026) |
| P3.5 | **Error de red o tiempo agotado en el cliente:** el error de red de la ficha, **sin** código de referencia, porque no llegó del servidor. Una respuesta HTTP 502 o 504 al cliente cuenta como error de red: se muestra el error de red de la ficha, sin código de referencia, sea cual sea su cuerpo, porque la genera un proxy o gateway y no el backend | REV; 502 y 504: OWNER (16/12/2026) |
| P3.6 | Resultado o código desconocido: el `unknown_code_error` de la ficha | Ficha |
| P3.7 | Preferencia de tema: en `localStorage`, clave `sbx-<producto>-theme` | REV |
| P3.8 | **Validación del correo en el cliente:** texto, una `@` y un dominio con al menos un punto, salvo que la ficha defina otra regla | REV |
| P3.9 | **Cierre de sesión en el cliente:** si el servidor no confirma el cierre (error de red, respuesta 5xx o 401), el cliente borra igual el token guardado y va al login del producto. La sesión del servidor vence sola por inactividad (P2.7) | OWNER (17/12/2026) |

## P4. Lo que la ficha debe definir siempre (si falta, `REQUIRES_DECISION`)
- **Negocio:** valores concretos de umbrales, duraciones y límites. No se aceptan `PENDIENTE`, `null` ni "por decidir".
- **Pantalla:** textos, campos y validaciones, cada botón con su conducta, estados visibles, destinos y rutas.
- **Servicios:** ruta, método, petición completa (P1.3 y P1.4), respuesta de cada caso con su código HTTP, y códigos de error.
- **Datos:** tablas y columnas, cuentas de prueba y cómo obtienen su contraseña (P2.2).
- **Integración:** qué otras pantallas consumen lo que esta emite (sesión, datos).

Cada punto de una ficha lleva su **origen**: `FUENTE` (material de Análisis o Supabase), `PERFIL` (este documento), `ESTANDAR`, `DECISION_OWNER` o `PENDIENTE`. Una ficha con algún `PENDIENTE` no pasa el análisis.
