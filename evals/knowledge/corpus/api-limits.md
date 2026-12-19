# API rate limits

The REST API allows 120 requests per minute per API token on the Team plan and 600 requests per minute on the Enterprise plan. The Starter plan has no API access.

When the limit is exceeded the API answers with status 429 and a Retry-After header that says how many seconds to wait.

Webhooks are retried up to 8 times over 24 hours with exponential backoff.
