# PostgreSQL / Flyway — skill L2

## Propósito
Procedimiento genérico por stack; el catálogo se resuelve por el pin del pedido.

## Entradas
Stack verificado, dominios PG-02, pin PG-01, contrato Fase 1 y manifiesto de arquitectura separados.

## Orden de trabajo
Verificar contrato de migración y dependencia Flyway desde evidencia de repo. Aplicar pruebas sobre un esquema efímero; no desplegar.

## Rollback (STD-DB-08)
Cada migración `V<n>` lleva su rollback `U<n>` fuera de la ubicación de Flyway. `U<n>` revierte solo los objetos de `V<n>` y termina quitando del historial de Flyway la fila de su propia versión, con guard para bases sin historial:

```sql
DO $lf_flyway$ BEGIN
  IF to_regclass('flyway_schema_history') IS NOT NULL THEN
    DELETE FROM flyway_schema_history WHERE version = '<n>';
  END IF;
END $lf_flyway$;
```

Sin ese paso, Flyway cree que `V<n>` sigue aplicada y no la reaplica al arrancar. Se revierte en orden inverso (solo la última versión aplicada).

## Verificación
Resolver `check_set_ref` mediante la fuente única de checks. Mantener estados blocking y shadow.

## Salida
Paquete de evidencias, comandos ejecutados y recibo de ensamblado; nunca autodeclarar GO.
