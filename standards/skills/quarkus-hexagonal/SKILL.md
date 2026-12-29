# Quarkus hexagonal — skill L2 (en sombra)

## Propósito
Procedimiento genérico para un servicio Java 21 con Quarkus y Maven organizado por capas hexagonales. El catálogo se
resuelve por el pin del pedido; las reglas STD-BEQ están pendientes de revisión del owner y no son obligatorias.
Referencia viva: el componente `core` de `paulozterra/saly-main`.
Alcance (CHG-1121): solo el proyecto `saly`. Fuera de ese perfil el ensamblado se detiene con
`SKILL_FUERA_DE_PROYECTO`; los lotes del sandbox siguen con sus skills de siempre.

## Entradas
Stack verificado, dominios PG-02, pin PG-01, contrato de la pantalla y la estructura de paquetes del componente.

## Orden de trabajo
1. Ubicar la capacidad: `<raíz>.<capacidad>` con sus tres capas. Lo que comparten varias capacidades va en
   `<raíz>.shared`; una clase directamente en la raíz no pertenece a ninguna.
2. Modelo y reglas del negocio en `domain`, en Java puro.
3. Casos de uso en `application`. El puerto de entrada de la capacidad vive en `application.port.in`; los puertos de
   salida son interfaces que la propia `application` declara.
4. Adaptadores en `infrastructure`: recursos REST y sus DTO, repositorios y clientes. Para usar otra capacidad, un
   adaptador en `infrastructure.adapter.out` llama a su puerto de entrada; nada más cruza de una capacidad a otra.
5. Antes de entregar, correr el conjunto de checks: la prueba de arquitectura dice qué dependencia sobra.

## Base de datos
- Cliente PostgreSQL con `DB_URL` (formato JDBC), `DB_USERNAME` y `DB_PASSWORD`. Sin `DB_URL` la fuente de datos queda
  inactiva y la app arranca igual.
- Migraciones en `src/main/resources/db/migration/V<n>__<nombre>.sql`, aplicadas por el despliegue con Flyway 11. La
  app no migra al arrancar; Flyway migra al arrancar solo en el perfil `%test`.
- Cada migración trae su reversa en `src/main/resources/db/rollback/U<n>__<nombre>.sql`, fuera de la carpeta que lee
  Flyway. La reversa también quita su versión de `flyway_schema_history` (STD-DB-08) y se prueba en ciclo: aplicar,
  revertir y volver a aplicar.

## Contrato y salud
- La app publica su OpenAPI en `/api/q/openapi` y solo con las operaciones que existen.
- La salud del servicio es `/api/q/health`, responde 200 sin base de datos y no incluye la fuente de datos. El estado de
  la base se consulta aparte en `/api/q/health/group/database`.
- Formato de errores (decisión del owner del 28/12/2026, CHG-1131): `ProblemDetail` de RFC 9457, con el tipo de
  contenido `application/problem+json` y los miembros `type`, `title`, `status`, `detail` e `instance`, más las
  extensiones `code` (el código de texto del catálogo del proyecto) y `trace_code` que exige D2 (STD-API-04); nunca el
  id interno del error. Los errores de varios campos viajan como otro miembro de extensión del mismo objeto. El formato
  no es un sobre propio (`{success,data,error,meta}`) ni el cuerpo de `RestResponse`; la clase `RestResponse<T>` de
  Quarkus solo puede usarse para devolver un `ProblemDetail` con su estado. La traducción de excepciones vive en el
  mapeador de errores de `infrastructure` (`ExceptionMapper` o `@ServerExceptionMapper`, el mismo que admite
  STD-BEQ-11). La salud y el OpenAPI no cambian de formato.

## Pruebas
- Pruebas de la app arrancada y su contrato contra un PostgreSQL desechable explícito; DevServices apagado.
- Una prueba de la salud con la base ausente.
- La prueba de arquitectura corre dentro de `mvn verify`, con clases de ejemplo que viven solo en las pruebas: un caso
  bueno que pasa y uno malo por regla que falla.

## Verificación
Resolver `check_set_ref` (`quarkus`) mediante la fuente única de checks. Sus checks declaran el repo de producto y corren
con `stack_checks.py run --set quarkus --root <clon>`, con `cwd` en el componente; están en sombra.

## Salida
Paquete de evidencias, comandos ejecutados y recibo de ensamblado; nunca autodeclarar GO.
