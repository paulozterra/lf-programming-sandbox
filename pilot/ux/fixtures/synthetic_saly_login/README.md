# Ensayo sintético de la etapa UX (CHG-1000)

Páginas **sintéticas**, escritas para la ruta. No son el prototipo de Saly ni derivan de él: llevan las medidas que la
prueba en vivo de req-1364 echó en falta (tarjeta de 420 px útiles y radio 24, titular de 44, "Iniciar sesión" en 32,
botón de 52 con texto 16 y radio 14, logo horizontal, diálogo centrado con ×, fondo con velo).

- `prototype/`: hace de prototipo privado (se cifra con una clave desechable en el ensayo).
- `impl_good/`: implementación fiel, con los ganchos `data-sbx-el`.
- `impl_old/`: implementación que siguió solo la ficha de hoy (panel partido, 22 px, botón de 44 y radio 12).
- `probe.json`, `annotations.json`: lo que escribe la rutina UX. `measurements.json`: medición guardada del prototipo
  sintético (para las pruebas sin navegador).

`python3 -m pilot.ux.synthetic_rehearsal` repite el ensayo completo en un navegador real (ver su docstring).
