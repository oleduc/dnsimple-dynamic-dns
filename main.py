import os
import shutil
import time
import requests
import yaml
import logging
from typing import List, Dict, Any, Callable
from dnsimple import Client
from dnsimple.struct import ZoneRecordUpdateInput
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

REQUEST_TIMEOUT_SECONDS = 10
MAX_RETRIES = 4
RETRY_BACKOFF_FACTOR = 0.5


class TimeoutHTTPAdapter(HTTPAdapter):
    """Applies a default timeout, since the DNSimple client never sets one."""

    def send(self, request, timeout=None, **kwargs):
        return super().send(request, timeout=timeout or REQUEST_TIMEOUT_SECONDS, **kwargs)


def create_dnsimple_client(api_token: str) -> Client:
    """Creates a DNSimple client that times out and retries transient failures."""
    client = Client(access_token=api_token)
    retry = Retry(
        total=MAX_RETRIES,
        backoff_factor=RETRY_BACKOFF_FACTOR,
        status_forcelist=[429, 500, 502, 503, 504],
        # PATCH is not retried by default; it is safe here because setting the same IP twice is idempotent.
        allowed_methods=['GET', 'PATCH'],
        raise_on_status=False,
    )
    client.session.mount(client.base_url, TimeoutHTTPAdapter(max_retries=retry))
    return client


class DNSUpdater:
    def __init__(self, config):
        self.config = config
        self.current_public_ip = None

    def collect_pages(self, api_call: Callable[[int], Any]) -> List[Any]:
        """Collects paginated results from a given API call."""
        results = []
        current_page = 1
        total_pages = 1

        while current_page <= total_pages:
            current_response = api_call(current_page)
            total_pages = current_response.pagination.total_pages
            results.extend(current_response.data)
            current_page += 1

        return results

    def get_current_external_ip(self, ip_service_url: str) -> str:
        """Fetches the current public IP address."""
        try:
            public_ip_response = requests.get(ip_service_url, timeout=REQUEST_TIMEOUT_SECONDS)
            public_ip_response.raise_for_status()  # Raises an exception for 4XX/5XX errors
            return public_ip_response.text
        except requests.RequestException as e:
            raise Exception('Failed to fetch public IP.') from e

    def get_current_config_zone(self, zone_name: str) -> Dict[str, Any]:
        """Finds the configuration for the specified DNS zone."""
        filtered_config_zones = [config_zone for config_zone in self.config['zones'] if config_zone['name'] == zone_name]
        if len(filtered_config_zones) != 1:
            raise Exception(f"Expected exactly one zone configuration for {zone_name}, found {len(filtered_config_zones)}.")

        return filtered_config_zones[0]

    def update_dns_records(self):
        """Updates DNS records based on the current public IP and specified configuration."""
        public_ip = self.get_current_external_ip(self.config['ip_service_url'])

        if self.current_public_ip == public_ip:
            logging.info("Public IP has not changed. Skipping DNS update.")
            return

        dnsimple_client = create_dnsimple_client(self.config['api_token'])
        zones = self.collect_pages(lambda page: dnsimple_client.zones.list_zones(self.config['account_id'], page=page))
        all_updates_succeeded = True

        for zone in zones:
            try:
                configured_zone = self.get_current_config_zone(zone.name)
            except Exception as e:
                logging.warning(e)
                continue

            try:
                records = self.collect_pages(
                    lambda page: dnsimple_client.zones.list_records(self.config['account_id'], zone.name, page=page))
            except Exception as e:
                logging.error(f"Failed to list DNS records for {zone.name}: {e}")
                all_updates_succeeded = False
                continue

            for record in records:
                config_records = [config_record for config_record in configured_zone['records']
                                  if config_record['name'] == record.name and record.type == 'A']
                if len(config_records) != 1:
                    continue

                try:
                    response = dnsimple_client.zones.update_record(
                        self.config['account_id'],
                        zone.name,
                        record.id,
                        ZoneRecordUpdateInput(content=public_ip)
                    )
                    if response.http_response.status_code == 200:
                        logging.info(f"Updated DNS record for {record.name}.{zone.name} to IP {public_ip}.")
                    else:
                        logging.error(f"Failed to update DNS record for {record.name}.{zone.name}.")
                        all_updates_succeeded = False
                except Exception as e:
                    logging.error(f"Exception updating DNS record for {record.name}.{zone.name}: {e}")
                    all_updates_succeeded = False

        if all_updates_succeeded:
            self.current_public_ip = public_ip
        else:
            logging.warning("Some DNS updates failed. They will be retried on the next cycle.")


def load_or_initialize_config():
    config_path = '/config/config.yml'
    example_config_path = 'example_config.yml'

    # Check if the config file exists
    if not os.path.exists(config_path):
        logging.warning(
            f"No config.yml found in {config_path}. Creating one from the example config. PLEASE EDIT THIS FILE WITH YOUR SETTINGS.")
        shutil.copy(example_config_path, config_path)

        with open(example_config_path, 'r') as file:
            example_config = file.read()
            print("\nExample config.yml content:\n")
            print(example_config)

        raise SystemExit("Please configure config.yml in /config directory and restart the script.")

    with open(config_path, 'r') as file:
        return yaml.safe_load(file)


def main():
    config = load_or_initialize_config()
    updater = DNSUpdater(config)

    try:
        while True:
            try:
                updater.update_dns_records()
            except Exception:
                logging.exception("DNS update failed. It will be retried on the next cycle.")
            time.sleep(config['update_frequency_seconds'])
    except KeyboardInterrupt:
        logging.info("Script terminated by user.")

if __name__ == '__main__':
    main()