# Synthetic RCA Workbench

This project uses generated monitoring episodes, a locally trained root-cause model, and isolated PostgreSQL runs to validate a corrective plan. It has its own Docker project and database volume.

## Run

```powershell
cd D:\RCA\synthetic-rca
docker compose up --build -d --wait
```

- [Streamlit dashboard](http://127.0.0.1:8511/)
- [FastAPI documentation](http://127.0.0.1:5090/docs)
- [Model metrics as JSON](http://127.0.0.1:5090/model)

Choose a scenario, trigger the alert, and follow **Collect evidence → Correlate and diagnose → Propose remediation → Run sandbox → Review**. Evidence includes generated Zabbix-style alerts, Graylog-style error counts, PCP-style host metrics, Grafana-style query trends, and a configuration snapshot. The sandbox then measures the proposed remedy in a real disposable PostgreSQL cluster. A revised plan requires fresh validation. Approval produces an operations ZIP.

The simulator covers storage exhaustion, lock contention, missing indexes, writer privileges, deployment schema mismatch, and missing evidence. The model receives derived evidence features. The scenario selector seeds the simulator and independently determines which sandbox fault will be recreated.

## Train the model

```powershell
python rca_model.py
```

The trainer fits a Bernoulli Naive Bayes classifier on 1,000 reproducible synthetic episodes and evaluates it on 300 separate noisy episodes. It writes the fitted probabilities, confusion matrix, and accuracy to `rca-model.json`. Restart or rebuild the API after training to load the new artifact. These results measure performance on this simulator.

The model abstains when there are too few signals or its score is below the configured threshold. Accepted diagnoses reference the telemetry that drove the score. A deterministic runbook defines each allowable action, and the sandbox blocks a runbook whose predicted cause is incompatible with the simulated fault. PostgreSQL and pgvector persist and retrieve incident records and runbooks.

## Verify

```powershell
python -m unittest -v
Get-Content -Raw test_workbench.py | docker compose exec -T -e 'RCA_TEST_DATABASE_URL=dbname=synthetic_rca' workbench python - -v
```

The Docker integration tests use temporary PostgreSQL schemas and the disposable sandbox worker.
