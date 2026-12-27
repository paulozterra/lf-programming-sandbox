-- Mutante del canario: la reversa borra la tabla pero deja la fila de V1 en el
-- historial de Flyway, así que V1 no vuelve a aplicarse.
DROP TABLE IF EXISTS deploy_probe;
