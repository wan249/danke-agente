# danke-agente
Trabajadores de Danke que corren en GitHub Actions (repositorio público, minutos gratis). No contienen claves ni datos:
todo se pide al panel con credenciales de un solo uso o se lee de los secretos cifrados del repositorio, y los registros salen cifrados.

- `agente/` — Agente WhatsApp (workflow `agente.yml`, lo enciende el panel).
- `mejora/` — «1% al día»: estratega, auditor, analista (workflow `mejora.yml`, lo enciende el panel).
- `tracking/` — Bot de tracking Flypack (workflow `tracking.yml`, cada 2 h de 06:00 a 22:00 Lima).
