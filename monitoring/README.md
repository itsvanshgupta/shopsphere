# ShopSphere Local Grafana (CloudWatch Reader)

This folder runs Grafana locally on your laptop in Docker (`127.0.0.1:3000` only) and reads metrics and Logs Insights directly from AWS CloudWatch using the AWS credentials in your terminal session.

## Start Grafana (Windows PowerShell)

1. Make sure AWS credentials are exported in your current terminal (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION=ap-south-1`, plus `AWS_SESSION_TOKEN` if using temporary credentials).
2. Start Grafana from the repo root:
   ```powershell
   docker compose -f monitoring/docker-compose.grafana.yml up -d
   ```
3. Open `http://localhost:3000` in your browser.
4. Log in with Grafana's default initial credentials (`admin` / `admin`) and set a new local password when prompted.
5. Open **Dashboards -> ShopSphere -> ShopSphere Production Overview**.

## Stop Grafana

```powershell
docker compose -f monitoring/docker-compose.grafana.yml down
```

## Security Notes

- **Local only:** Port `3000` is bound strictly to `127.0.0.1`, never `0.0.0.0`.
- **Use a read-only IAM key:** Use temporary credentials (`AWS_SESSION_TOKEN`) or an IAM policy limited to `CloudWatchReadOnlyAccess` / `CloudWatchLogsReadOnlyAccess` when viewing dashboards from your laptop. Never commit AWS keys into YAML or JSON files.
