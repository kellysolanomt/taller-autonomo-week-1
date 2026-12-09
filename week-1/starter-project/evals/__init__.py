"""Código de evaluación de IncidentOps (corpus canónico, corridas con MLflow).

Vive fuera de `src/`: las capas de dominio, aplicación y adaptadores de entrada tienen
prohibido importar `mlflow` (TID251), así que la evaluación nunca se filtra al negocio.
"""
