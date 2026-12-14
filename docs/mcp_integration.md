# Read-only tool contracts

The SDK discovers four registered FastMCP tools at runtime. Both the host and server check authorized scope. They use an in-process transport. Set native=true for an operator-registered native route and configure an HTTPS URL and token_env. Otherwise use a bounded GET gateway returning records. No tool accepts a URL, command, SQL statement or arbitrary datasource query.

|Source and tool|Native mapping|Evidence limits|
|---|---|---|
|Zabbix get_disk_usage|history.get with hosts[host].disk_item, numeric float percent|One trusted filesystem item|
|Graylog get_error_logs|[Search scripting API](https://go2docs.graylog.org/current/making_sense_of_your_log_data/simple_search_scripting_api.htm) /api/search/messages with source and service filters|At most 50 messages, no fixed cause filter|
|PCP get_cpu_usage|[pmproxy fetch](https://pcp.readthedocs.io/en/latest/api/index.html) GET /pmapi/fetch with a preprovisioned context and cpu_percent_metric for the host|One scalar percentage, no conversion of cumulative counters. Use a restricted bearer proxy. Historical replay requires a gateway|
|Grafana query_datasource|[Datasource query API](https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/api-legacy/data_source/) /api/ds/query with a configured Prometheus uid and host-specific disk_expression|One numeric percent frame. Treat as derivative evidence|

Only operator-defined bindings are accepted. Admin edits narrow host sets and enable or disable an existing source. Map the source to the intended host precisely. The server trusts this configuration. PCP and Grafana JSON contracts, like the Zabbix and Graylog contracts, have been exercised with mocked HTTP responses only. No live success has been verified. Separate service-specific controls and read-only account verification remain required.
