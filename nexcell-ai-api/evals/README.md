# Evaluaciones del asistente

Miden si el chatbot hace lo correcto: usa la herramienta adecuada, responde con datos reales,
no vende cuando no debe y no se deja manipular. Cada caso corre sobre una base SQLite temporal
(no toca MySQL) pero **usa el modelo real de Groq**, así que consume tokens.

    py -m evals.run_evals --lista
    py -m evals.run_evals
    py -m evals.run_evals --repeat 3
    py -m evals.run_evals --solo venta_completa

- Los casos están en `evals/casos.py`. Para sumar uno, copiá uno existente y cambiá los datos.
- El detalle de cada corrida queda en `evals/resultados/` (no se sube a Git).
- El modelo no es determinista: usá `--repeat 3` para ver qué tan consistente es cada caso.
- Si Groq responde con límite de uso (429), subí `--pausa` (por ejemplo `--pausa 5`).
