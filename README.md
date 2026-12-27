# dnsimple-dynamic-dns

https://hub.docker.com/r/oleduc/dnsimple-dynamic-dns

## Description

A dynamic DNS updater that automatically keeps DNSimple A records in sync with the current external IP address of the host it runs on. Ideal for home servers, IoT devices, or any setup where the public IP changes frequently.

## Prerequisites

- Docker or Podman
- Docker Compose (optional)
- Python 3.13 or later (only if running outside of Docker)

## Getting Started

### 1. Clone the repository

```sh
git clone https://github.com/oleduc/dnsimple-dynamic-dns.git
cd dnsimple-dynamic-dns
```

### 2. Configure

Create a `config/` directory and copy the example:

```sh
mkdir -p config
cp example_config.yml config/config.yml
```

Edit `config/config.yml` with your DNSimple API token, account ID, and the DNS zones and records to keep updated. If no config is found on startup, the script copies the example automatically and exits with instructions.

### 3. Run with Docker Compose

```sh
docker compose up -d
```

To stop:

```sh
docker compose down
```

### 4. Run with Docker directly

```sh
docker build -t dnsimple-dynamic-dns .
docker run -d -v $(pwd)/config:/config dnsimple-dynamic-dns
```

## Configuration reference

| Key | Description | Example |
|-----|-------------|---------|
| `account_id` | DNSimple account ID | `123456` |
| `api_token` | DNSimple API access token | `abc123...` |
| `update_frequency_seconds` | How often to check and update (seconds) | `600` |
| `ip_service_url` | URL returning the current public IP as plain text | `https://api.ipify.org` |
| `zones` | List of DNS zones with records to update | see below |

Each zone entry has a `name` (e.g. `example.com`) and a list of `records`. Use `name: ""` for the root domain record.

```yaml
zones:
  - name: "example.com"
    records:
      - name: ""       # root domain → example.com
      - name: "www"    # → www.example.com
      - name: "home"   # → home.example.com
```

## Error handling

- DNSimple requests time out after 10 seconds. Timeouts, connection errors, rate limiting (429) and server errors (5xx) are retried up to 4 times with exponential backoff, honouring the `Retry-After` header when present.
- If an update still fails, or the public IP can't be fetched, the error is logged and the update is attempted again after `update_frequency_seconds`.

## Troubleshooting

- Verify `config/config.yml` contains correct DNSimple credentials and zone/record names.
- Ensure the container has outbound network access to DNSimple's API and the IP resolution service.
- Inspect container logs: `docker logs <container_name>`

## Contributing

Contributions are welcome. For major changes, please open an issue first to discuss what you'd like to change.

## License

This project is open-source under the MIT License.
