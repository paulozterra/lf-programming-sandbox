# Regla oficial de cada regla de la ficha (CHG-1127)

Un archivo por ficha (`<ficha>.json`, esquema `SBX_OFFICIAL_RULE_REFS_V1`) dice, para cada regla `SBX-…` de la
ficha, de qué regla oficial del Núcleo deriva y en qué versión:

```json
{"schema_version": "SBX_OFFICIAL_RULE_REFS_V1", "fixture": "sbx_<ficha>",
 "rules": [{"rule_code": "SBX-…", "official": {"rule": "<código oficial>", "version": 2}},
           {"rule_code": "SBX-…", "official": null, "status": "SIN_REGLA_OFICIAL"}]}
```

- Solo el **código** y el **número de versión** de la regla oficial (decisión del owner, 28/12/2026). Nunca su texto,
  sus casos, sus tablas ni ningún otro contenido del Núcleo (regla 3 de `CLAUDE.md`).
- `SIN_REGLA_OFICIAL` cuando la regla no tiene regla publicada en el Núcleo (por ejemplo, Inicio de Saly al
  28/12/2026, que no tiene nodo propio). Una regla que no aparece en el archivo sale como "sin vincular".
- Va fuera de `analysis/fixtures/<ficha>/` a propósito: no cambia el `SOURCE_PIN` de la ficha ni lo que leen los
  pedidos ya admitidos (regla 8).
- Lo usa `pilot/audit/rule_verdicts.py` para la columna "Regla oficial" de la tabla de reglas cumplidas de la
  auditoría. Lo llena quien arma la ficha (Análisis), con una lectura de solo lectura del Núcleo.
