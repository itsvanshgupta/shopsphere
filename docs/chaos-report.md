# Chaos test report

Run: 2026-12-12 13:38 UTC, local Docker stack with real AWS SQS development queues.

## 1. Payment service stopped during 30 orders

**Hypothesis:** Orders wait in SQS and all get paid after restart.

- Orders accepted while payment-service was stopped: 30/30
- Status while stopped: {'PENDING': 30}
- All 30 orders PAID 20.0 s after restart
- Orders lost: 0

**Result:** PASS

## 2. Product service frozen

**Hypothesis:** The circuit breaker opens and order calls fail fast with 503.

- HTTP codes while paused: [503, 503, 503, 503, 503, 503, 503, 503]
- Response times (s): [9.57, 9.38, 9.57, 9.5, 9.66, 0.01, 0.03, 0.01]
- Circuit state after the calls: {'state': 'OPEN', 'seconds_until_retry': 29}
- First successful order 30.1 s after unpause

**Result:** PASS

## 3. 30% random payment failures

**Hypothesis:** SQS retries until every order is paid.

- 30% of payment attempts raise a simulated gateway timeout
- Simulated failures seen in logs: 5
- Final statuses: {'PAID': 20} (all paid after 23.3 s more)

**Result:** PASS

## 4. Poison messages and redrive

**Hypothesis:** Messages land in the DLQ and complete after redrive.

- 5 orders placed while every payment attempt failed
- Messages reached the dead-letter queue after 59.7 s (status then: {'PENDING': 5})
- Messages moved back with redrive: 6
- All orders PAID 36.2 s after redrive

**Result:** PASS

## 5. Order queue unreachable

**Hypothesis:** The order is cancelled cleanly and stock is restored.

- Order request returned HTTP 503 in 0.4 s: Order could not be queued, please try again
- Order status: {'CANCELLED': 1}
- Stock before 438, after 438

**Result:** PASS

## 6. MySQL restarted

**Hypothesis:** Services reconnect without being restarted.

- Catalog request while MySQL was stopped: HTTP 503
- Catalog answered again 2.9 s after MySQL started
- New orders paid: {'PAID': 3}

**Result:** PASS

## 7. AI service stopped

**Hypothesis:** The shop keeps working and /api/ai returns a JSON 503.

- /api/ai while stopped: HTTP 503 {'error': 'service temporarily unavailable'}
- Shop kept working: 3 orders placed and paid

**Result:** PASS

## Not covered here

The bad-deploy rollback drill needs the EC2 server, so it has not been run.
