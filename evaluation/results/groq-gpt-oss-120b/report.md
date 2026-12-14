# Evaluation results: groq-gpt-oss-120b

9 cases: 23 planted bugs in 6 cases, plus 3 clean cases with no bugs. Model: `openai/gpt-oss-120b @ https://api.groq.com/openai/v1`.

| Mode | Runs | Bugs caught | Recall | Precision | False positives | On clean code | Acceptable extras | Tokens | Time |
|---|---|---|---|---|---|---|---|---|---|
| ruff | 1 | 7.0 / 23 | 30% | 100% | 0.0 | 0.0 | 0.0 | 0 | 1s |
| single | 1 | 21.0 / 23 | 91% | 81% | 5.0 | 4.0 | 1.0 | 29,932 | 179s |
| multi | 1 | 22.0 / 23 | 96% | 79% | 6.0 | 4.0 | 2.0 | 48,882 | 337s |
| multi+tools | 1 | 22.0 / 23 | 96% | 81% | 5.0 | 1.0 | 3.0 | 49,257 | 331s |

Numbers are averages per run. Recall = planted bugs found. Precision = findings that point at a planted bug, out of all findings except known minor extras.

## Recall by kind of bug

| Mode | logic | performance | security |
|---|---|---|---|
| ruff | 20% | 33% | 33% |
| single | 100% | 100% | 87% |
| multi | 100% | 100% | 93% |
| multi+tools | 100% | 100% | 93% |

## Each planted bug

How many runs caught it.

| Case | Bug | Kind | ruff | single | multi | multi+tools |
|---|---|---|---|---|---|---|
| auth_js | reflected-xss | security | · | 1/1 | 1/1 | 1/1 |
| auth_js | missing-await-bcrypt | security | · | 1/1 | 1/1 | 1/1 |
| auth_js | insecure-reset-token | security | · | 1/1 | 1/1 | 1/1 |
| auth_js | eval-user-input | security | · | 1/1 | 1/1 | 1/1 |
| file_service | path-traversal-download | security | · | 1/1 | 1/1 | 1/1 |
| file_service | command-injection-thumbnail | security | 1/1 | 1/1 | 1/1 | 1/1 |
| file_service | unsafe-yaml-load | security | 1/1 | 1/1 | 1/1 | 1/1 |
| flask_users | hardcoded-jwt-secret | security | 1/1 | 1/1 | 1/1 | 1/1 |
| flask_users | sqli-user-search | security | 1/1 | 1/1 | 1/1 | 1/1 |
| flask_users | idor-get-order | security | · | 1/1 | 1/1 | 1/1 |
| flask_users | missing-admin-check | security | · | 1/1 | 1/1 | 1/1 |
| orders_perf | n-plus-one-customers | performance | · | 1/1 | 1/1 | 1/1 |
| orders_perf | filter-in-python | performance | · | 1/1 | 1/1 | 1/1 |
| orders_perf | blocking-sleep-in-async | performance | 1/1 | 1/1 | 1/1 | 1/1 |
| orders_perf | missing-await-refresh | logic | · | 1/1 | 1/1 | 1/1 |
| payments_logic | coupon-expiry-inverted | logic | · | 1/1 | 1/1 | 1/1 |
| payments_logic | average-divide-by-zero | logic | · | 1/1 | 1/1 | 1/1 |
| payments_logic | pagination-off-by-one | logic | · | 1/1 | 1/1 | 1/1 |
| payments_logic | mutable-default-groups | logic | 1/1 | 1/1 | 1/1 | 1/1 |
| webhook_handler | missing-signature-accepted | security | · | 1/1 | 1/1 | 1/1 |
| webhook_handler | timing-unsafe-compare | security | · | · | · | · |
| webhook_handler | payload-logged | security | · | · | 1/1 | 1/1 |
| webhook_handler | tls-verify-disabled | security | 1/1 | 1/1 | 1/1 | 1/1 |

## False positives (first run of each mode)

**ruff** (0)
- none

**single** (5)
- `docker-compose.yml:7 Hardcoded PostgreSQL password`
- `docker-compose.yml:17 Hardcoded database connection string`
- `core/repository.py:19 Unvalidated pagination parameter`
- `core/repository.py:33 Incorrect use of await with synchronous delete`
- `shop/reports.py:37 Potential cache clearing after population`

**multi** (6)
- `docker-compose.yml:6 Hardcoded PostgreSQL user`
- `docker-compose.yml:17 Hardcoded database connection string with credentials`
- `core/repository.py:33 Incorrect await on SQLAlchemy delete`
- `core/settings.py:30 Empty DATABASE_URL overrides default`
- `app/files.py:50 Uncaught FileNotFoundError when storage directory is missing`
- `app/users_api.py:75 Repeated import of bcrypt inside function`

**multi+tools** (5)
- `core/repository.py:25 Negative page offset`
- `app/files.py:49 Missing handling for absent storage directory`
- `app/users_api.py:75 Repeated import of bcrypt inside function`
- `shop/reports.py:11 Empty IN clause`
- `shop/reports.py:37 Cache flush after setting values`

