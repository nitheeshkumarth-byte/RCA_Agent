# Deployment profiles

* Windows, Ubuntu and WSL2 PostgreSQL development use [the local guide](development_guide.md). The Windows profile runs on port 8010. PostgreSQL, pgvector, the SDK checkpoint saver, OPA and the isolated Docker fixture are exercised together.
* Distributed development uses docker-compose.yml. Supply DB_PASSWORD and MQ_PASSWORD as protected variables. Run docker compose up --build --wait on a machine with port 8000 free. The service initializes PostgreSQL using Alembic and workers consume RabbitMQ tasks. Configure an accessible OLLAMA_URL, or explicitly use EMBEDDING_PROVIDER=off for text-only testing. host.docker.internal requires host gateway support. Compose uses a preview worker and cannot approve packages.
* Lightweight offline development uses scripts/setup.ps1 or scripts/setup.sh. These explicitly select SQLite in the absence of a configured database and retain the original local behavior.
* Enterprise integration requires [additional services and controls](enterprise_deployment.md). No production rollout was performed.

Do not direct test scripts at production databases. The evaluation project and demo use separate volumes. Use docker compose stop with the same project and configuration to preserve state. To stop the Windows profile without reloading credentials, stop the named rca-local containers in Docker Desktop after stopping the API.
