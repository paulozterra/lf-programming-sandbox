# Salida de despliegue: paquete `DEPLOY_HANDOFF_PACKAGE_V2`

Este repo entrega a la plantilla de despliegue de Ronald un **paquete** por cada pedido completo. Es un JSON que dice
qué se construye, con qué SHA, qué cambió, qué migraciones trae, qué variables necesita (solo por nombre) y cómo se
vuelve atrás. Este repo **no despliega nada** (regla 5): el sandbox solo se valida, se planifica o se prueba en local.

Piezas: CHG-1100 (esquema y validador), CHG-1101 (sección `deploy` del perfil), CHG-1102 (Dockerfiles y `/health`),
CHG-1103 (generador) y CHG-1104 (este documento).

## El contrato

Esquema: [`deploy_handoff_package_v2.schema.json`](deploy_handoff_package_v2.schema.json) (JSON Schema 2020-12).
Es el contrato v2 del documento del 10/12 más `database.path`. Bloques:

| Bloque | Qué lleva |
|---|---|
| `schema_version`, `project` | `DEPLOY_HANDOFF_PACKAGE_V2` y el nombre del proyecto en la plantilla (`lf-sandbox`). |
| `identity` | `repo`, `commit_sha` (SHA de main), `pr`, `chg`, `merged_at` y `package_sha256`; además, en los generados aquí: `request`, `lots[]` (lote, PR, CHG), `generated_at`, `profile_sha256` y `compared_to` (contra qué se calculó lo que cambió). |
| `units[]` | `name`, `changed`, `platform` (`linux/arm64` o `linux/amd64`) y `build` (`context`, `dockerfile`). |
| `runtime` | Por unidad: `port`, `health_path` y `env[]` **solo por nombre** (`name`, `type`, `secret`, `secret_ref` si es secreto). Nunca `value` ni `default`. |
| `database` | `path` de las migraciones y `migrations[]` con `file`, `checksum` (sha256) y `order` (1..n). |
| `app_resources` | Recursos de la app (módulo y validación en Floci), si los hay. |
| `quality` | `ci_status: success`, `ci_run` (enlace a la corrida) e `integration_tests`. |
| `external_config` | Cambios fuera de la app (ALB, Cognito, WAF, CloudFront, DNS); vacío en el sandbox. |
| `risk` | `level`, `breaking_changes`, `rollback` y `maintenance_window`. |

### Huecos (`PACKAGE_GAP`)

Un hueco es un dato que todavía no existe, por ejemplo `dockerfile: null`, `health_path: null` o `ci_run: null`.
El esquema lo acepta, y el validador lo lista como `PACKAGE_GAP:<campo>` con la unidad, el archivo o el lote si
corresponde. Ejemplo: `PACKAGE_GAP:units.build.dockerfile unit=web`.

Un hueco no invalida el paquete. Le dice a la plantilla qué falta antes de poder construir.

### Reglas además del esquema

- Ninguna unidad ni variable repetida.
- `runtime` solo nombra unidades declaradas.
- Un secreto lleva `secret_ref`.
- Las migraciones van en orden 1..n, sin repetidos.
- Nada con forma de credencial: claves de nube, tokens, llaves privadas, JWT, hashes bcrypt o URLs con usuario y clave. Un hallazgo da `CREDENTIAL_SHAPED`.
- `package_sha256` es el sha256 de la forma canónica del paquete: ese campo en `null`, claves ordenadas, JSON compacto y UTF-8.

### Validación contra el perfil

Con el perfil del proyecto, el validador también exige lo siguiente:

- cada `units[].name` existe en `deploy.units` del perfil;
- el contexto, el Dockerfile, la plataforma, el puerto y el health coinciden con el perfil; un hueco no cuenta como diferencia;
- los entornos del paquete están en el perfil.

### Validar a mano

```bash
python3 -m pilot.workflow_entrypoint pilot/deploy/package_v2.py validate deploy/packages/<paquete>.json
```

- Sin `--profile`, el perfil se busca por `project` en `pilot/config/projects/`.
- Con `--no-profile`, se omite y el informe lo anota.
- `--json` da el informe `DEPLOY_PACKAGE_VALIDATION_V1`.
- Sale con código 1 si algún paquete es inválido.

Para recalcular el `package_sha256`:

```bash
python3 -m pilot.workflow_entrypoint pilot/deploy/package_v2.py sha256 deploy/packages/<paquete>.json
```

En [`fixtures/`](fixtures/) están dos ejemplos de la forma de la plantilla, y las pruebas los validan:

- `sandbox-gap.json`, el de Ronald para este repo;
- `example-two-services.json`, con nombres ficticios.

## La sección `deploy` del perfil

La sección `deploy` en `pilot/config/projects/<proyecto>.json` (`LF_PROJECT_DEPLOY_V1`) es genérica y opcional.
Tiene estos campos:

- `project_name`;
- `units[]`: `name`, `path`, `build`, `platform`, `port`, `health_path` y `env` por nombre;
- `migrations`: herramienta, carpeta y unidad que migra, o `null`;
- `environments`;
- `trigger`: `workflow_dispatch` o `tag`.

Un perfil **sin** `deploy` no genera paquetes, y eso no es un error.

El sandbox declara:

- `time-service` en `apps/time-service`, puerto 8080, health `/health`;
- `web` en `frontend`, puerto 8080, health `/`;
- las dos unidades en `linux/arm64`, con Dockerfile en la carpeta de la unidad;
- migraciones Flyway del backend;
- entornos solo `["local"]` y disparo `workflow_dispatch`.

Los `secret_ref` son de ejemplo (`lf-sandbox/...`): ningún valor vive en el repo.

## El generador (al completar un pedido)

El generador es [`generate_package.py`](generate_package.py) y lo corre el workflow `deploy-package.yml`. Es un paso
**aislado**: nada lo espera y, si falla, la cadena sigue igual.

### Cuándo corre

- Cuando termina el T9 y cuando termina el CI de main.
- Cada 3 h, como red de seguridad.
- A mano, con `workflow_dispatch`, para un pedido.

### Qué hace por cada pedido

1. Toma el pedido si llegó a `CHAIN_COMPLETE_VERIFIED`, con todos sus lotes en main. Usa el SHA de main de ese momento.
2. Espera a que el CI de main esté verde en ese SHA.
3. Arma el paquete:
   - `identity`: repo, SHA, pedido, PR y CHG de sus lotes, fecha.
   - Unidades que cambiaron: desde el paquete anterior del proyecto o, si no hay, desde la base del pedido.
   - Migraciones nuevas, con su sha256 y orden.
   - Variables por nombre, tomadas del perfil.
   - `quality`: el CI de main con su enlace.
   - `risk`: bajo por defecto, con rollback "Redesplegar la imagen anterior". Las migraciones nuevas lo suben a medio. Una migración ya aplicada que se modificó lo sube a alto.
   - El `package_sha256` canónico.
4. Lo valida contra el esquema y el perfil.
5. Abre un PR en **borrador** en la rama `lf/deploy-package/<req>-<sha12>`, con un solo archivo:
   `deploy/packages/<req>-<sha12>.json`. No le pone etiquetas él mismo: lo integra Política C (CHG-1110) cuando
   el pedido está cerrado por T9 y el paquete es el que `generate_package.py` regenera en ese commit, con el mismo CI
   de main citado. Si algo no cuadra, Política C dice el código en el pedido y el owner puede etiquetarlo a mano.
   El paquete entra a main por el Train, como cualquier PR.
6. Comenta en el issue del pedido el nombre del paquete, el PR, el sha256 y sus `PACKAGE_GAP`.

### Idempotencia

Hay un solo paquete por pedido. El generador no hace nada en estos casos:

- el perfil no tiene `deploy`;
- el archivo ya está en main;
- la rama ya existe;
- el issue ya tiene el comentario;
- el pedido está en [`generator.json`](generator.json), que lista los pedidos que se completaron antes de que existiera el generador.

### Qué imprime

Cada corrida deja líneas `DEPLOY_PACKAGE_*`:

- `DRAFT`: publicó un borrador;
- `SKIPPED`: no había nada que hacer;
- `WAIT_MAIN_CI`: espera el CI de main;
- `INVALID`: el paquete no validó;
- `ERROR`: falló.

Además imprime `API_CALLS:DEPLOY_PACKAGE:<n>`. Sin pedidos pendientes hace 0 llamadas; por pedido, unas 5.

### En seco, sin escribir nada remoto

```bash
python3 -m pilot.workflow_entrypoint pilot/deploy/generate_package.py --dry-run --request req-N [--sha <sha de main>] [--ci-run <url>] [--out paquete.json]
```

Un ensayo en seco sobre un SHA histórico usa el perfil de hoy.

## Cómo lo consume la plantilla de Ronald

La plantilla de despliegue de Ronald es privada y vive fuera de este repo. Su pipeline corre en GitHub Actions con
OIDC y sigue estos pasos:

1. valida el paquete v2;
2. construye la imagen ARM64;
3. sube la imagen al registro;
4. corre las migraciones;
5. despliega el servicio;
6. comprueba el health;
7. deja un recibo.

Para este repo, la plantilla se usa así:

- `APP_REPO` = `paulozterra/lf-programming-sandbox`.
- El paquete es el nombre del archivo sin `.json`, por ejemplo `req-1426-0123456789ab`. La plantilla lo lee de
  `deploy/packages/<nombre>.json` en `main`, así que solo cuenta un paquete que ya entró a main.
- La plantilla se dispara con `workflow_dispatch` (paquete y entorno) o con un tag `deploy/<entorno>/<nombre>`, nunca
  con un push a main.
- El recibo queda como artefacto `receipt` en la corrida de la plantilla.

## Solo local

El sandbox **nunca** se despliega en la nube: es la regla 5, y no hay ningún endpoint de AWS en el código.

- Su perfil declara solo `environments: ["local"]`.
- Con el sandbox, Ronald solo valida, hace `plan` o prueba en local (`environment: "local"`).
- Las imágenes se construyen y se prueban en el CI (job `deploy-images`): `linux/arm64` declarado y construido, y
  `/health`, `/api/time` y las rutas del frontend probadas en la arquitectura del runner.

## Pendientes

- **Dónde vuelve el recibo** (`DEPLOY_RECEIPT_V1`): lo responde Ronald. Hasta entonces el recibo queda solo en su
  corrida, y este repo no lo lee.
- **Llevar `deploy` a la especificación multiproyecto** para Saly: la sección ya es genérica, pero el perfil de Saly y
  su alta en la especificación multiproyecto quedan por hacer, sin datos reales en este repo (regla 3).
