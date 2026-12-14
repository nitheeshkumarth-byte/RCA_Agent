test:
	uv run --frozen pytest
ui:
	npm --prefix frontend ci
	npm --prefix frontend run build
fixture:
	docker build -t rca-fixture:1 sandbox_templates/database_storage_failure
run: ui fixture
	DATABASE_URL=sqlite:///rca.db MODE=demo SANDBOX=docker uv run --frozen uvicorn backend.app.main:app
